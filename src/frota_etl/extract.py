"""Leitura da planilha Google."""

import time
import gspread
import pandas as pd


def extrair_planilha(
    credenciais: str, sheet_id: str, aba: str, colunas: dict[str, str],
    tentativas: int = 3,
) -> pd.DataFrame:
    """Extrai valores com espera crescente para falhas transitórias."""
    erro: Exception | None = None
    for tentativa in range(tentativas):
        try:
            cliente = gspread.service_account(filename=credenciais)
            planilha = cliente.open_by_key(sheet_id)
            pagina = planilha.worksheet(aba) if aba else planilha.get_worksheet(0)
            valores = pagina.get_all_values()
            nomes = valores[0] if valores else list(colunas.values())
            linhas = valores[1:] if valores else []
            largura = len(nomes)
            registros: list[dict[str, str]] = []
            for linha in linhas:
                preenchida = linha + [""] * (largura - len(linha))
                registros.append(dict(zip(nomes, preenchida[:largura])))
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
            return pd.DataFrame(registros, columns=nomes, dtype=str)
        except Exception as exc:
            erro = exc
            if tentativa == tentativas - 1:
                raise RuntimeError(f"Falha ao extrair a planilha após {tentativas} tentativas: {exc}") from exc
            time.sleep(2**tentativa)
    raise RuntimeError("Falha inesperada na extração") from erro
