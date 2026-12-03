"""Leitura incremental da planilha Google."""

import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

import gspread
import pandas as pd
from google.auth.exceptions import TimeoutError as GoogleTimeoutError
from google.auth.exceptions import TransportError
from gspread.exceptions import APIError
from gspread.utils import rowcol_to_a1


@dataclass
class ResultadoExtracao:
    dados: pd.DataFrame
    total_linhas: int
    linha_inicial: int | None
    linha_final: int | None
    ultimo_carimbo: str
    motivo_fallback: str | None = None


def calcular_intervalo(
    ultima_linha_salva: int | None, total_linhas: int, margem: int
) -> tuple[int, int] | None:
    """Calcula as linhas a ler, ou retorna None quando não há dados novos."""
    if total_linhas < 2:
        return None
    if ultima_linha_salva is None or total_linhas < ultima_linha_salva:
        return 2, total_linhas
    if total_linhas <= ultima_linha_salva:
        return None
    return max(2, ultima_linha_salva - max(0, margem)), total_linhas


def _chamar_api(
    funcao: Callable[..., Any],
    *args: Any,
    tentativas: int = 3,
    **kwargs: Any,
) -> Any:
    """Repete cada chamada remota após falhas transitórias."""
    esperas = (2, 4, 8)
    erro: Exception | None = None
    for tentativa in range(tentativas + 1):
        try:
            return funcao(*args, **kwargs)
        except Exception as exc:
            erro = exc
            if tentativa == tentativas or not _erro_transitorio(exc):
                raise
            espera = esperas[min(tentativa, len(esperas) - 1)]
            logging.getLogger(__name__).warning(
                "Falha temporária na API do Sheets; nova tentativa em %ss: %s",
                espera,
                exc,
            )
            time.sleep(espera)
    raise RuntimeError("Falha inesperada na chamada à API") from erro


def _erro_transitorio(erro: Exception) -> bool:
    """Identifica falhas de transporte e respostas temporárias da API."""
    if isinstance(
        erro,
        (TransportError, GoogleTimeoutError, TimeoutError, ConnectionError),
    ):
        return True
    if isinstance(erro, APIError):
        codigo = erro.response.status_code
        return codigo in {408, 429} or 500 <= codigo < 600
    return False


def extrair_da_aba(
    pagina: Any,
    colunas: dict[str, str],
    ultima_linha_salva: int | None = None,
    ultimo_carimbo: str | None = None,
    margem: int = 50,
    completo: bool = False,
    chamar_api: Callable[..., Any] | None = None,
) -> ResultadoExtracao:
    """Lê o cabeçalho, verifica a marca e extrai apenas o intervalo necessário."""
    api = chamar_api or (lambda funcao, *args: funcao(*args))
    nomes = api(pagina.row_values, 1)
    carimbos = api(pagina.col_values, 1)
    total_linhas = len(carimbos)
    if not nomes:
        nomes = list(colunas.values())

    encontradas = set(nomes)
    obrigatorias = {"timestamp", "responsavel", "cidade", "km"}
    faltantes = {
        colunas[campo]
        for campo in obrigatorias
        if campo in colunas and colunas[campo] not in encontradas
    }
    if not any(
        campo in colunas and colunas[campo] in encontradas
        for campo in ("carro", "placa")
    ):
        faltantes.add("Carro ou Placa")
    if faltantes:
        raise ValueError(
            "Colunas esperadas ausentes: "
            f"{', '.join(sorted(faltantes))}. "
            f"Colunas encontradas: {', '.join(nomes)}"
        )

    motivo_fallback = None
    if completo:
        intervalo = (2, total_linhas) if total_linhas >= 2 else None
    elif ultima_linha_salva is None:
        motivo_fallback = "marca d'água ausente"
        intervalo = calcular_intervalo(None, total_linhas, margem)
    elif total_linhas < ultima_linha_salva:
        motivo_fallback = (
            f"planilha encolheu ({total_linhas} linhas; "
            f"marca d'água na linha {ultima_linha_salva})"
        )
        intervalo = (2, total_linhas) if total_linhas >= 2 else None
    else:
        carimbo_atual = api(pagina.row_values, ultima_linha_salva)
        valor_atual = carimbo_atual[0] if carimbo_atual else ""
        if valor_atual != (ultimo_carimbo or ""):
            motivo_fallback = (
                f"carimbo divergente na linha {ultima_linha_salva}"
            )
            intervalo = (2, total_linhas) if total_linhas >= 2 else None
        else:
            intervalo = calcular_intervalo(
                ultima_linha_salva, total_linhas, margem
            )

    if intervalo is None:
        dados = pd.DataFrame(columns=nomes, dtype=str)
        return ResultadoExtracao(
            dados=dados,
            total_linhas=total_linhas,
            linha_inicial=None,
            linha_final=None,
            ultimo_carimbo=carimbos[-1] if total_linhas else "",
            motivo_fallback=motivo_fallback,
        )

    inicio, fim = intervalo
    ultima_coluna = re.sub(r"\d+$", "", rowcol_to_a1(1, len(nomes)))
    valores = api(pagina.get, f"A{inicio}:{ultima_coluna}{fim}")
    registros = []
    for linha in valores:
        preenchida = list(linha) + [""] * (len(nomes) - len(linha))
        registro = preenchida[:len(nomes)]
        if any(str(valor).strip() for valor in registro):
            registros.append(registro)

    dados = pd.DataFrame(registros, columns=nomes, dtype=str)
    return ResultadoExtracao(
        dados=dados,
        total_linhas=total_linhas,
        linha_inicial=inicio,
        linha_final=fim,
        ultimo_carimbo=carimbos[-1] if total_linhas else "",
        motivo_fallback=motivo_fallback,
    )


def extrair_planilha(
    credenciais: str,
    sheet_id: str,
    aba: str,
    colunas: dict[str, str],
    ultima_linha_salva: int | None = None,
    ultimo_carimbo: str | None = None,
    margem: int = 50,
    completo: bool = False,
) -> ResultadoExtracao:
    """Abre a planilha e executa a extração com retry em cada chamada API."""
    cliente = _chamar_api(gspread.service_account, filename=credenciais)
    planilha = _chamar_api(cliente.open_by_key, sheet_id)
    pagina = (
        _chamar_api(planilha.worksheet, aba)
        if aba
        else _chamar_api(planilha.get_worksheet, 0)
    )
    return extrair_da_aba(
        pagina,
        colunas,
        ultima_linha_salva,
        ultimo_carimbo,
        margem,
        completo,
        chamar_api=_chamar_api,
    )
