"""Ponto de entrada do ETL."""

import argparse
import logging
import unicodedata
from logging.handlers import RotatingFileHandler
from pathlib import Path
from datetime import datetime
from .database import conectar, fazer_backup, importar_relacao_excel, inicializar
from .extract import extrair_planilha
from .load import carregar
from .settings import COLUNAS, ler_config
from .transform import RegistroTransformado, transformar_linha, validar_consistencia


def _normalizar_cabecalho(valor: object) -> str:
    texto = unicodedata.normalize("NFKD", str(valor or "").strip().lower())
    return "".join(
        caractere for caractere in texto
        if unicodedata.category(caractere) != "Mn"
    )


def configurar_logging() -> None:
    """Registra detalhes no arquivo e um resumo no console."""
    Path("logs").mkdir(exist_ok=True)
    formato = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    arquivo = RotatingFileHandler(
        "logs/etl.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8"
    )
    arquivo.setFormatter(formato)
    console = logging.StreamHandler()
    console.setFormatter(formato)
    logging.basicConfig(level=logging.INFO, handlers=[arquivo, console])


def exportar(destino: str, registros: list[RegistroTransformado]) -> Path:
    """Adiciona os registros coletados diretamente na planilha de controle."""
    from openpyxl import load_workbook

    arquivo = Path(destino)
    if not arquivo.exists():
        raise FileNotFoundError(f"Planilha destino não encontrada: {arquivo}")

    workbook = load_workbook(arquivo)
    aba = workbook.worksheets[0]

    cabecalhos = {}
    linha_cabecalho = None
    for numero_linha in range(1, min(20, aba.max_row) + 1):
        for numero_coluna in range(1, aba.max_column + 1):
            valor = aba.cell(numero_linha, numero_coluna).value
            chave = _normalizar_cabecalho(valor)
            if "respons" in chave:
                chave = "responsavel"
            cabecalhos[chave] = numero_coluna
        if any(chave.startswith("data") for chave in cabecalhos) and "placa" in cabecalhos:
            linha_cabecalho = numero_linha
            break
    if linha_cabecalho is None:
        raise ValueError("Cabeçalhos da planilha destino não foram encontrados")

    def coluna(*nomes):
        for nome in nomes:
            chave = nome.lower()
            if chave in cabecalhos:
                return cabecalhos[chave]
        return None

    mapa = {
        "placa": coluna("placa"),
        "modelo": coluna("modelo"),
        "responsavel": coluna("responsavel"),
        "setor": coluna("setor"),
        "cidade": coluna("cidade", "cidades"),
        "km": coluna("km atual", "km"),
        "data": coluna("data"),
    }
    faltantes = [campo for campo, indice in mapa.items() if indice is None]
    if faltantes:
        raise ValueError(
            "Colunas obrigatórias ausentes na planilha destino: "
            + ", ".join(faltantes)
        )
    linha_inicial = linha_cabecalho + 1
    ultima_linha = linha_cabecalho
    for linha in range(linha_inicial, aba.max_row + 1):
        if any(aba.cell(linha, numero_coluna).value is not None for numero_coluna in cabecalhos.values()):
            ultima_linha = linha

    linha_destino = ultima_linha + 1
    formato_data = "mm-dd-yy"
    if mapa["data"]:
        for linha in range(linha_inicial, aba.max_row + 1):
            if aba.cell(linha, mapa["data"]).value is not None:
                formato_data = aba.cell(linha, mapa["data"]).number_format
                break

    existentes = set()
    for linha in range(linha_cabecalho + 1, aba.max_row + 1):
        valor_data = aba.cell(linha, mapa["data"]).value if mapa["data"] else None
        if isinstance(valor_data, datetime):
            valor_data = valor_data.strftime("%Y-%m-%d")
        valores_linha = (
            str(valor_data or "").strip(),
            str(aba.cell(linha, mapa["placa"]).value or "").strip(),
            str(aba.cell(linha, mapa["km"]).value or "").strip(),
            str(aba.cell(linha, mapa["responsavel"]).value or "").strip(),
        )
        existentes.add(valores_linha)

    for registro in registros:
        if not registro.valido:
            continue
        if registro.data_hora is None:
            raise ValueError("Registro válido sem data/hora para exportação")
        data = datetime.strptime(registro.data_hora, "%Y-%m-%d %H:%M:%S")
        assinatura = (
            data.strftime("%Y-%m-%d"),
            registro.placa,
            str(registro.km),
            registro.responsavel,
        )
        if assinatura in existentes:
            continue
        if mapa["data"]:
            celula = aba.cell(linha_destino, mapa["data"])
            celula.value = data
            celula.number_format = formato_data
        valores = {
            "placa": registro.placa,
            "modelo": registro.modelo,
            "responsavel": registro.responsavel,
            "setor": registro.setor,
            "cidade": registro.cidade,
            "km": registro.km,
        }
        for campo, numero_coluna in mapa.items():
            if campo in valores and numero_coluna:
                aba.cell(linha_destino, numero_coluna).value = valores[campo]
        existentes.add(assinatura)
        linha_destino += 1

    workbook.save(arquivo)
    return arquivo


def executar(dry_run: bool, exportar_excel: bool) -> int:
    configurar_logging()
    log = logging.getLogger(__name__)
    config = ler_config()
    dataframe = extrair_planilha(
        config.google_credenciais,
        config.google_sheet_id,
        config.google_aba,
        COLUNAS,
    )
    registros = [
        transformar_linha(linha.to_dict(), COLUNAS)
        for _, linha in dataframe.iterrows()
    ]
    validar_consistencia(registros, config.limite_salto_km)
    if dry_run:
        rejeitados = [item for item in registros if not item.valido]
        log.info(
            "Dry-run: lidos=%d, válidos=%d, rejeitados=%d",
            len(registros),
            len(registros) - len(rejeitados),
            len(rejeitados),
        )
        return 0

    conexao = conectar(config.db_path)
    try:
        inicializar(conexao)
        fazer_backup(config.db_path)
        importar_relacao_excel(conexao, config.excel_relacao)
        resumo = carregar(conexao, registros, config.auto_cadastrar_veiculo)
        if exportar_excel:
            destino = exportar(config.excel_destino, registros)
            log.info("Planilha atualizada em %s", destino)
        log.info(
            "Resumo: lidos=%d, inseridos=%s, ignorados=%s, rejeitados=%s, "
            "veículos novos=%s, motoristas novos=%s",
            len(registros),
            resumo["inseridos"],
            resumo["ignorados"],
            dict(resumo["rejeitados"]),
            resumo["veiculos_novos"],
            resumo["motoristas_novos"],
        )
        return 0
    finally:
        conexao.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="ETL de uso da frota")
    parser.add_argument("--dry-run", action="store_true", help="valida sem gravar")
    parser.add_argument("--exportar-excel", action="store_true", help="adiciona registros na planilha de controle")
    parser.add_argument("--exportar-csv", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        return executar(args.dry_run, args.exportar_excel or args.exportar_csv)
    except Exception:
        logging.getLogger(__name__).exception("ETL falhou")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
