"""Ponto de entrada do ETL."""

import argparse
import logging
import sqlite3
import unicodedata
from logging.handlers import RotatingFileHandler
from pathlib import Path
from datetime import date, datetime
from .database import (
    buscar_ids_existentes,
    buscar_ids_legados_existentes,
    buscar_historico_posterior_km,
    buscar_referencias_km,
    completar_setores,
    conectar,
    fazer_backup,
    importar_relacao_excel,
    inicializar,
    ler_registros_aceitos,
    ler_marca_dagua,
    ler_registros_rejeitados,
)
from .extract import extrair_planilha
from .load import carregar
from .settings import COLUNAS, ler_config
from .transform import (
    MOTIVOS_REJEICAO_KM,
    RegistroTransformado,
    transformar_linha,
    validar_consistencia,
)


def _normalizar_cabecalho(valor: object) -> str:
    texto = unicodedata.normalize("NFKD", str(valor or "").strip().lower())
    return "".join(
        caractere for caractere in texto
        if unicodedata.category(caractere) != "Mn"
    )


def _normalizar_data_excel(valor: object) -> str:
    if isinstance(valor, (date, datetime)):
        return valor.strftime("%Y-%m-%d")
    texto = str(valor or "").strip()
    for formato in (
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
    ):
        try:
            return datetime.strptime(texto, formato).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return texto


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
    from openpyxl.styles.numbers import is_date_format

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
    formato_data = "dd/mm/yyyy"
    if mapa["data"]:
        for linha in range(linha_inicial, aba.max_row + 1):
            celula_data = aba.cell(linha, mapa["data"])
            if (
                celula_data.value is not None
                and is_date_format(celula_data.number_format)
            ):
                formato_data = celula_data.number_format
                break

    existentes = set()
    for linha in range(linha_cabecalho + 1, aba.max_row + 1):
        valor_data = aba.cell(linha, mapa["data"]).value if mapa["data"] else None
        valores_linha = (
            _normalizar_data_excel(valor_data),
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


def executar(
    dry_run: bool, exportar_excel: bool, completo: bool = False
) -> int:
    configurar_logging()
    log = logging.getLogger(__name__)
    config = ler_config()
    chave = f"{config.google_sheet_id}:{config.google_aba}"
    conexao = None
    try:
        if dry_run:
            if config.db_path.is_file():
                uri = config.db_path.resolve().as_uri() + "?mode=ro"
                conexao = sqlite3.connect(uri, uri=True)
        else:
            conexao = conectar(config.db_path)
            inicializar(conexao)
            fazer_backup(config.db_path)
            importar_relacao_excel(conexao, config.excel_relacao)
            setores_atualizados = completar_setores(conexao)
            if any(setores_atualizados.values()):
                log.info(
                    "Setores preenchidos: registros=%d, rejeitados=%d",
                    setores_atualizados["registros"],
                    setores_atualizados["registros_rejeitados"],
                )

        marca = None
        if conexao is not None:
            tabela = conexao.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'controle_carga'"
            ).fetchone()
            if tabela:
                marca = ler_marca_dagua(conexao, chave)

        resultado = extrair_planilha(
            config.google_credenciais,
            config.google_sheet_id,
            config.google_aba,
            COLUNAS,
            ultima_linha_salva=marca[0] if marca else None,
            ultimo_carimbo=marca[1] if marca else None,
            margem=config.margem_linhas,
            completo=completo,
        )
        registros = [
            transformar_linha(linha.to_dict(), COLUNAS)
            for _, linha in resultado.dados.iterrows()
        ]
        ja_existentes = 0
        if conexao is not None and registros:
            ids_lidos = {registro.id_origem for registro in registros}
            aceitos = buscar_ids_existentes(conexao, ids_lidos)
            aceitos.update(buscar_ids_legados_existentes(conexao, registros))
            ja_existentes = sum(
                registro.id_origem in aceitos for registro in registros
            )
            processados = buscar_ids_existentes(
                conexao, ids_lidos, incluir_rejeitados=True
            )
            processados.update(
                buscar_ids_legados_existentes(
                    conexao, registros, incluir_rejeitados=True
                )
            )
            registros = [
                registro
                for registro in registros
                if registro.id_origem not in processados
            ]
        if completo and conexao is not None:
            tabelas = {
                linha[0]
                for linha in conexao.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if {"registros_rejeitados", "veiculos"} <= tabelas:
                rejeitados = ler_registros_rejeitados(conexao, COLUNAS)
                ids_lidos = {registro.id_origem for registro in registros}
                registros.extend(
                    registro
                    for registro in rejeitados
                    if registro.id_origem not in ids_lidos
                )

        referencias = {}
        if conexao is not None and registros:
            tabelas = {
                linha[0]
                for linha in conexao.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if {"registros", "veiculos"} <= tabelas:
                referencias = buscar_referencias_km(conexao, registros)
        validar_consistencia(registros, config.limite_salto_km, referencias)
        registros_novos = list(registros)
        historicos = []
        if conexao is not None and registros:
            referencias_historicas, historicos = buscar_historico_posterior_km(
                conexao, registros
            )
            ids_no_lote = {registro.id_origem for registro in registros}
            historicos = [
                registro
                for registro in historicos
                if registro.id_origem not in ids_no_lote
            ]
            if historicos:
                placas_afetadas = {registro.placa for registro in historicos}
                cadeia = [
                    registro
                    for registro in registros
                    if registro.placa in placas_afetadas
                ] + historicos
                for registro in cadeia:
                    if registro.motivo in MOTIVOS_REJEICAO_KM:
                        registro.motivo = None
                validar_consistencia(
                    cadeia, config.limite_salto_km, referencias_historicas
                )
                registros.extend(historicos)

        modo = "completo" if completo else "incremental"
        intervalo = (
            f"{resultado.linha_inicial}-{resultado.linha_final}"
            if resultado.linha_inicial is not None
            else "nenhum (sem linhas novas)"
        )
        if resultado.motivo_fallback:
            log.warning("Fallback para leitura completa: %s", resultado.motivo_fallback)
        log.info(
            "Carga modo=%s, intervalo=%s, total_linhas=%d, linhas_lidas=%d",
            modo,
            intervalo,
            resultado.total_linhas,
            len(resultado.dados),
        )

        if dry_run:
            rejeitados = [item for item in registros_novos if not item.valido]
            log.info(
                "Dry-run: lidos=%d, já existentes=%d, válidos=%d, rejeitados=%d",
                len(resultado.dados),
                ja_existentes,
                len(registros_novos) - len(rejeitados),
                len(rejeitados),
            )
            return 0

        if (
            not completo
            and resultado.linha_inicial is None
            and resultado.motivo_fallback is None
            and not exportar_excel
        ):
            log.info(
                "Resumo: lidos=0, inseridos=0, já existentes=0, rejeitados={}, "
                "veículos novos=0, motoristas novos=0"
            )
            return 0

        if conexao is None:
            raise RuntimeError("Conexão com o banco indisponível para a carga")
        resumo = carregar(
            conexao,
            registros,
            config.auto_cadastrar_veiculo,
            (
                chave,
                resultado.total_linhas,
                resultado.ultimo_carimbo,
            ) if resultado.total_linhas else None,
            ids_reavaliados={registro.id_origem for registro in historicos},
        )
        if exportar_excel:
            destino = exportar(
                config.excel_destino, ler_registros_aceitos(conexao)
            )
            log.info("Planilha atualizada em %s", destino)
        log.info(
            "Resumo: lidos=%d, inseridos=%s, já existentes=%s, rejeitados=%s, "
            "veículos novos=%s, motoristas novos=%s",
            len(resultado.dados),
            resumo["inseridos"],
            ja_existentes + resumo["ignorados"],
            dict(resumo["rejeitados"]),
            resumo["veiculos_novos"],
            resumo["motoristas_novos"],
        )
        return 0
    finally:
        if conexao is not None:
            conexao.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="ETL de uso da frota")
    parser.add_argument("--dry-run", action="store_true", help="valida sem gravar")
    parser.add_argument("--completo", action="store_true", help="lê toda a planilha e reavalia rejeitados")
    parser.add_argument("--exportar-excel", action="store_true", help="adiciona registros na planilha de controle")
    parser.add_argument("--exportar-csv", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        return executar(
            args.dry_run,
            args.exportar_excel or args.exportar_csv,
            args.completo,
        )
    except Exception:
        logging.getLogger(__name__).exception("ETL falhou")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
