import re

import pandas as pd
import pytest
from google.auth.exceptions import RefreshError, TransportError
from gspread.exceptions import APIError
from requests import Response

from frota_etl.extract import (
    _chamar_api,
    calcular_intervalo,
    extrair_da_aba,
)
from frota_etl.settings import COLUNAS


class PlanilhaFalsa:
    def __init__(self, linhas):
        self.linhas = linhas
        self.intervalos = []

    def row_values(self, linha):
        return self.linhas[linha - 1] if linha <= len(self.linhas) else []

    def col_values(self, coluna):
        valores = [linha[coluna - 1] if len(linha) >= coluna else "" for linha in self.linhas]
        while valores and not valores[-1]:
            valores.pop()
        return valores

    def get(self, intervalo):
        self.intervalos.append(intervalo)
        inicio, fim = map(int, re.findall(r"\d+", intervalo))
        return self.linhas[inicio - 1:fim]


def _linhas(qtd_respostas=4):
    cabecalho = [
        "Carimbo de data/hora",
        "Responsável",
        "Cidade",
        "Quilometragem",
        "Carro",
    ]
    return [cabecalho] + [
        [f"01/12/2026 10:00:{indice:02}", "Pessoa Teste", "Cidade", "100", "Modelo ABC1D23"]
        for indice in range(qtd_respostas)
    ]


def _direto(funcao, *args):
    return funcao(*args)


def test_calcular_intervalo():
    assert calcular_intervalo(None, 10, 50) == (2, 10)
    assert calcular_intervalo(10, 10, 50) is None
    assert calcular_intervalo(10, 12, 3) == (7, 12)
    assert calcular_intervalo(4, 8, 50) == (2, 8)
    assert calcular_intervalo(10, 8, 50) == (2, 8)


def test_extract_falls_back_to_full_range_when_sheet_shrank():
    pagina = PlanilhaFalsa(_linhas(3))

    resultado = extrair_da_aba(
        pagina,
        COLUNAS,
        ultima_linha_salva=6,
        ultimo_carimbo="saved-stamp",
        chamar_api=_direto,
    )

    assert resultado.motivo_fallback.startswith("planilha encolheu")
    assert (resultado.linha_inicial, resultado.linha_final) == (2, 4)
    assert pagina.intervalos == ["A2:E4"]
    assert len(resultado.dados) == 3


def test_extract_falls_back_when_saved_stamp_changed():
    linhas = _linhas(4)
    linhas[2][0] = "reordered timestamp"
    pagina = PlanilhaFalsa(linhas)

    resultado = extrair_da_aba(
        pagina,
        COLUNAS,
        ultima_linha_salva=3,
        ultimo_carimbo="original timestamp",
        chamar_api=_direto,
    )

    assert resultado.motivo_fallback == "carimbo divergente na linha 3"
    assert (resultado.linha_inicial, resultado.linha_final) == (2, 5)
    assert pagina.intervalos == ["A2:E5"]
    assert isinstance(resultado.dados, pd.DataFrame)
    assert all(isinstance(valor, str) for valor in resultado.dados.values.flat)


def test_complete_read_ignores_watermark():
    pagina = PlanilhaFalsa(_linhas(4))

    resultado = extrair_da_aba(
        pagina,
        COLUNAS,
        ultima_linha_salva=3,
        ultimo_carimbo="different",
        margem=2,
        completo=True,
        chamar_api=_direto,
    )

    assert resultado.motivo_fallback is None
    assert (resultado.linha_inicial, resultado.linha_final) == (2, 5)
    assert pagina.intervalos == ["A2:E5"]


def test_extract_reads_only_recent_rows_and_discards_blank_rows():
    linhas = _linhas(8)
    linhas[6] = ["", "", "", "", ""]
    pagina = PlanilhaFalsa(linhas)

    resultado = extrair_da_aba(
        pagina,
        COLUNAS,
        ultima_linha_salva=7,
        ultimo_carimbo=linhas[6][0],
        margem=2,
        chamar_api=_direto,
    )

    assert (resultado.linha_inicial, resultado.linha_final) == (5, 9)
    assert pagina.intervalos == ["A5:E9"]
    assert len(resultado.dados) == 4
    assert all(isinstance(valor, str) for valor in resultado.dados.values.flat)


def test_api_call_retries_with_expected_backoff(monkeypatch):
    esperas = []
    chamadas = []
    monkeypatch.setattr("frota_etl.extract.time.sleep", esperas.append)

    def falha_uma_vez():
        chamadas.append(True)
        if len(chamadas) == 1:
            raise TransportError("transient")
        return "ok"

    assert _chamar_api(falha_uma_vez) == "ok"
    assert len(chamadas) == 2
    assert esperas == [2]


def test_api_call_uses_all_three_backoff_delays(monkeypatch):
    esperas = []
    monkeypatch.setattr("frota_etl.extract.time.sleep", esperas.append)

    def falha():
        raise TransportError("persistent")

    with pytest.raises(TransportError, match="persistent"):
        _chamar_api(falha)

    assert esperas == [2, 4, 8]


def test_api_call_retries_server_errors_but_not_bad_requests(monkeypatch):
    esperas = []
    monkeypatch.setattr("frota_etl.extract.time.sleep", esperas.append)
    chamadas = []

    def erro_api(codigo):
        resposta = Response()
        resposta.status_code = codigo
        resposta._content = (
            f'{{"error":{{"code":{codigo},"message":"erro","status":"ERROR"}}}}'
        ).encode()
        return APIError(resposta)

    def falha_temporaria():
        chamadas.append(True)
        if len(chamadas) == 1:
            raise erro_api(503)
        return "ok"

    assert _chamar_api(falha_temporaria) == "ok"
    assert esperas == [2]

    esperas.clear()
    with pytest.raises(APIError):
        _chamar_api(lambda: (_ for _ in ()).throw(erro_api(400)))
    assert esperas == []

    with pytest.raises(RefreshError):
        _chamar_api(
            lambda: (_ for _ in ()).throw(RefreshError("bad credentials"))
        )
    assert esperas == []
