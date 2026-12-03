"""Persistencia SQLite e backups."""

import shutil
import sqlite3
import unicodedata
from datetime import datetime
from pathlib import Path

from .settings import COLUNAS
from .transform import (
    MOTIVOS_REJEICAO_KM,
    RegistroTransformado,
    chave_nome,
    converter_km,
    gerar_id_origem_legado,
    normalizar_nome,
    normalizar_placa,
    normalizar_texto,
    transformar_linha,
)

def chave_texto(valor: object) -> str:
    texto = unicodedata.normalize("NFKD", str(valor or "").strip().lower())
    return "".join(caractere for caractere in texto if unicodedata.category(caractere) != "Mn")


SCHEMA = """
CREATE TABLE IF NOT EXISTS veiculos (
    id_veiculo INTEGER PRIMARY KEY,
    placa TEXT NOT NULL UNIQUE,
    modelo TEXT,
    ativo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS motoristas (
    id_motorista INTEGER PRIMARY KEY,
    nome TEXT NOT NULL,
    nome_chave TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS registros (
    id_registro INTEGER PRIMARY KEY,
    id_origem TEXT NOT NULL UNIQUE,
    id_veiculo INTEGER NOT NULL REFERENCES veiculos(id_veiculo),
    id_motorista INTEGER NOT NULL REFERENCES motoristas(id_motorista),
    km INTEGER NOT NULL CHECK (km >= 0),
    data_hora TEXT NOT NULL,
    cidade TEXT,
    setor TEXT,
    rejeitado INTEGER NOT NULL DEFAULT 0 CHECK (rejeitado IN (0, 1))
);
CREATE INDEX IF NOT EXISTS idx_registros_veiculo_data
    ON registros(id_veiculo, data_hora);
CREATE TABLE IF NOT EXISTS registros_rejeitados (
    id_rejeitado INTEGER PRIMARY KEY,
    id_origem TEXT NOT NULL UNIQUE,
    data_hora_original TEXT,
    placa TEXT,
    responsavel TEXT,
    setor TEXT,
    cidade TEXT,
    km TEXT,
    modelo TEXT,
    motivo TEXT NOT NULL,
    registrado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    rejeitado INTEGER NOT NULL DEFAULT 1 CHECK (rejeitado IN (0, 1))
);
CREATE TABLE IF NOT EXISTS controle_carga (
    chave TEXT PRIMARY KEY,
    ultima_linha INTEGER NOT NULL,
    ultimo_carimbo TEXT NOT NULL,
    atualizado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
"""

VIEW_SCHEMA = """
DROP VIEW IF EXISTS vw_registros;
CREATE VIEW vw_registros AS
WITH dados AS (
    SELECT
        v.placa,
        v.modelo,
        m.nome AS responsavel,
        r.setor,
        r.cidade,
        r.km,
        r.data_hora,
        r.rejeitado,
        r.data_hora AS data_ordenacao_bruta,
        r.id_origem
    FROM registros AS r
    JOIN veiculos AS v ON v.id_veiculo = r.id_veiculo
    JOIN motoristas AS m ON m.id_motorista = r.id_motorista
    UNION ALL
    SELECT
        rj.placa,
        rj.modelo,
        rj.responsavel,
        rj.setor,
        rj.cidade,
        rj.km,
        rj.data_hora_original AS data_hora,
        rj.rejeitado,
        CASE
            WHEN length(trim(COALESCE(rj.data_hora_original, ''))) = 19
             AND substr(trim(rj.data_hora_original), 3, 1) = '/'
             AND substr(trim(rj.data_hora_original), 6, 1) = '/'
             AND substr(trim(rj.data_hora_original), 11, 1) = ' '
            THEN substr(trim(rj.data_hora_original), 7, 4) || '-' ||
                 substr(trim(rj.data_hora_original), 4, 2) || '-' ||
                 substr(trim(rj.data_hora_original), 1, 2) ||
                 substr(trim(rj.data_hora_original), 11, 9)
            ELSE NULL
        END AS data_ordenacao_bruta,
        rj.id_origem
    FROM registros_rejeitados AS rj
    WHERE NOT EXISTS (
        SELECT 1 FROM registros AS r
        WHERE r.id_origem = rj.id_origem
    )
),
ordenados AS (
    SELECT
        *,
        CASE
            WHEN substr(data_hora, 3, 1) = '/'
             AND strftime(
                 '%d/%m/%Y %H:%M:%S', data_ordenacao_bruta
             ) = trim(data_hora)
            THEN data_ordenacao_bruta
            WHEN substr(data_hora, 5, 1) = '-'
             AND strftime(
                 '%Y-%m-%d %H:%M:%S', data_ordenacao_bruta
             ) = trim(data_hora)
            THEN data_ordenacao_bruta
            ELSE NULL
        END AS data_ordenacao
    FROM dados
)
SELECT
    placa,
    modelo,
    responsavel,
    setor,
    cidade,
    km,
    data_hora,
    rejeitado
FROM ordenados
ORDER BY data_ordenacao IS NULL, data_ordenacao, id_origem;
"""


def conectar(caminho: Path) -> sqlite3.Connection:
    """Abre o banco e ativa chaves estrangeiras."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conexao = sqlite3.connect(caminho)
    conexao.execute("PRAGMA foreign_keys = ON")
    return conexao


def atualizar_view_registros(conexao: sqlite3.Connection) -> None:
    """Recria somente a view de registros."""
    conexao.executescript(VIEW_SCHEMA)
    conexao.commit()


def inicializar(conexao: sqlite3.Connection) -> None:
    """Cria tabelas e a view sem apagar dados existentes."""
    tabelas = {
        linha[0]
        for linha in conexao.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    if "registros" in tabelas:
        colunas_registros = {
            linha[1] for linha in conexao.execute("PRAGMA table_info(registros)")
        }
        if "rejeitado" not in colunas_registros:
            conexao.execute(
                """ALTER TABLE registros ADD COLUMN rejeitado
                INTEGER NOT NULL DEFAULT 0 CHECK (rejeitado IN (0, 1))"""
            )
    if "registros_rejeitados" in tabelas:
        colunas_rejeitados = {
            linha[1]
            for linha in conexao.execute("PRAGMA table_info(registros_rejeitados)")
        }
        if "rejeitado" not in colunas_rejeitados:
            conexao.execute(
                """ALTER TABLE registros_rejeitados ADD COLUMN rejeitado
                INTEGER NOT NULL DEFAULT 1 CHECK (rejeitado IN (0, 1))"""
            )

    conexao.executescript(SCHEMA)
    colunas_motoristas = {
        linha[1] for linha in conexao.execute("PRAGMA table_info(motoristas)")
    }
    if "setor" not in colunas_motoristas:
        conexao.execute("ALTER TABLE motoristas ADD COLUMN setor TEXT")
    conexao.execute(
        """UPDATE registros SET rejeitado = CASE
        WHEN EXISTS (
            SELECT 1 FROM registros_rejeitados
            WHERE registros_rejeitados.id_origem = registros.id_origem
        ) THEN 1 ELSE 0 END"""
    )
    conexao.execute("UPDATE registros_rejeitados SET rejeitado = 1")
    conexao.execute("DROP VIEW IF EXISTS vw_registros_km")
    atualizar_view_registros(conexao)
    conexao.commit()


def ler_marca_dagua(conexao: sqlite3.Connection, chave: str) -> tuple[int, str] | None:
    """Retorna a última linha e o carimbo associados à planilha."""
    linha = conexao.execute(
        "SELECT ultima_linha, ultimo_carimbo FROM controle_carga WHERE chave = ?",
        (chave,),
    ).fetchone()
    return (linha[0], linha[1]) if linha else None


def gravar_marca_dagua(
    conexao: sqlite3.Connection,
    chave: str,
    ultima_linha: int,
    ultimo_carimbo: str,
) -> None:
    """Grava a marca d'água sem confirmar a transação do chamador."""
    conexao.execute(
        """INSERT INTO controle_carga (chave, ultima_linha, ultimo_carimbo)
        VALUES (?, ?, ?)
        ON CONFLICT(chave) DO UPDATE SET
            ultima_linha = excluded.ultima_linha,
            ultimo_carimbo = excluded.ultimo_carimbo,
            atualizado_em = datetime('now', 'localtime')""",
        (chave, ultima_linha, ultimo_carimbo),
    )


def buscar_referencias_km(
    conexao: sqlite3.Connection,
    registros: list[RegistroTransformado],
) -> dict[str, tuple[int, str]]:
    """Busca o registro mais recente anterior ao primeiro registro novo."""
    primeiras_datas: dict[str, str] = {}
    for registro in registros:
        if not registro.valido or not registro.data_hora:
            continue
        data_anterior = primeiras_datas.get(registro.placa)
        if data_anterior is None or registro.data_hora < data_anterior:
            primeiras_datas[registro.placa] = registro.data_hora

    veiculos: dict[str, int] = {}
    placas = sorted(primeiras_datas)
    for inicio in range(0, len(placas), 900):
        lote = placas[inicio:inicio + 900]
        placeholders = ",".join("?" for _ in lote)
        linhas = conexao.execute(
            f"SELECT id_veiculo, placa FROM veiculos WHERE placa IN ({placeholders})",
            lote,
        )
        veiculos.update({placa: id_veiculo for id_veiculo, placa in linhas})

    referencias = {}
    for placa in placas:
        id_veiculo = veiculos.get(placa)
        if id_veiculo is None:
            continue
        linha = conexao.execute(
            """SELECT r.km, r.data_hora FROM registros AS r
            WHERE r.id_veiculo = ? AND r.data_hora <= ?
            AND NOT EXISTS (
                SELECT 1 FROM registros_rejeitados AS rejeitado
                WHERE rejeitado.id_origem = r.id_origem
            )
            ORDER BY r.data_hora DESC, r.id_registro DESC
            LIMIT 1""",
            (id_veiculo, primeiras_datas[placa]),
        ).fetchone()
        if linha:
            referencias[placa] = (linha[0], linha[1])
    return referencias


def buscar_historico_posterior_km(
    conexao: sqlite3.Connection,
    registros: list[RegistroTransformado],
) -> tuple[dict[str, tuple[int, str]], list[RegistroTransformado]]:
    """Busca leituras posteriores e rejeições de KM dos veículos afetados."""
    primeiras_datas: dict[str, str] = {}
    for registro in registros:
        if (
            registro.data_hora
            and (registro.valido or registro.motivo in MOTIVOS_REJEICAO_KM)
        ):
            data_atual = primeiras_datas.get(registro.placa)
            if data_atual is None or registro.data_hora < data_atual:
                primeiras_datas[registro.placa] = registro.data_hora

    referencias: dict[str, tuple[int, str]] = {}
    historico: list[RegistroTransformado] = []
    ids_vistos: set[str] = set()
    for placa, primeira_data in primeiras_datas.items():
        veiculo = conexao.execute(
            "SELECT id_veiculo FROM veiculos WHERE placa = ?", (placa,)
        ).fetchone()
        if veiculo is None:
            continue
        id_veiculo = veiculo[0]
        anterior = conexao.execute(
            """SELECT r.km, r.data_hora FROM registros AS r
            WHERE r.id_veiculo = ? AND r.data_hora < ? AND r.rejeitado = 0
            AND NOT EXISTS (
                SELECT 1 FROM registros_rejeitados AS rejeitado
                WHERE rejeitado.id_origem = r.id_origem
            )
            ORDER BY r.data_hora DESC, r.id_registro DESC LIMIT 1""",
            (id_veiculo, primeira_data),
        ).fetchone()
        if anterior:
            referencias[placa] = (anterior[0], anterior[1])

        linhas = conexao.execute(
            """SELECT r.id_origem, r.data_hora, v.placa, v.modelo, m.nome,
            r.setor, r.cidade, r.km
            FROM registros AS r
            JOIN veiculos AS v ON v.id_veiculo = r.id_veiculo
            JOIN motoristas AS m ON m.id_motorista = r.id_motorista
            WHERE r.id_veiculo = ? AND r.data_hora >= ? AND r.rejeitado = 0
            AND NOT EXISTS (
                SELECT 1 FROM registros_rejeitados AS rejeitado
                WHERE rejeitado.id_origem = r.id_origem
            )
            ORDER BY r.data_hora, r.id_registro""",
            (id_veiculo, primeira_data),
        )
        for id_origem, data_hora, placa_atual, modelo, responsavel, setor, cidade, km in linhas:
            data_original = datetime.strptime(
                data_hora, "%Y-%m-%d %H:%M:%S"
            ).strftime("%d/%m/%Y %H:%M:%S")
            historico.append(
                RegistroTransformado(
                    id_origem=id_origem,
                    data_hora_original=data_original,
                    placa_original=placa_atual,
                    responsavel_original=responsavel,
                    setor_original=setor or "",
                    cidade_original=cidade or "",
                    km_original=str(km),
                    modelo_original=modelo or "",
                    data_hora=data_hora,
                    placa=placa_atual,
                    responsavel=responsavel,
                    setor=setor or "",
                    cidade=cidade or "",
                    modelo=modelo or "",
                    km=km,
                )
            )
            ids_vistos.add(id_origem)

        motivos = tuple(MOTIVOS_REJEICAO_KM)
        rejeitados = conexao.execute(
            """SELECT id_origem, data_hora_original, placa, responsavel, setor,
            cidade, km, modelo FROM registros_rejeitados
            WHERE UPPER(REPLACE(REPLACE(placa, '-', ''), ' ', '')) = ?
            AND motivo IN (?, ?)""",
            (placa, *motivos),
        )
        for id_origem, data_hora, placa_atual, responsavel, setor, cidade, km, modelo in rejeitados:
            resposta = {
                COLUNAS["timestamp"]: data_hora,
                COLUNAS["responsavel"]: responsavel,
                COLUNAS["setor"]: setor,
                COLUNAS["cidade"]: cidade,
                COLUNAS["km"]: km,
                COLUNAS["modelo"]: modelo,
                COLUNAS["placa"]: placa_atual,
            }
            registro = transformar_linha(resposta, COLUNAS)
            if (
                id_origem not in ids_vistos
                and registro.valido
                and registro.data_hora
                and registro.data_hora >= primeira_data
            ):
                registro.id_origem = id_origem
                historico.append(registro)
                ids_vistos.add(id_origem)
    return referencias, historico


def buscar_ids_existentes(
    conexao: sqlite3.Connection,
    ids_origem: set[str],
    incluir_rejeitados: bool = False,
) -> set[str]:
    """Localiza IDs já aceitos ou, opcionalmente, já rejeitados."""
    existentes = set()
    tabelas = ["registros"]
    if incluir_rejeitados:
        tabelas.append("registros_rejeitados")
    valores = sorted(ids_origem)
    for inicio in range(0, len(valores), 900):
        lote = valores[inicio:inicio + 900]
        if not lote:
            continue
        placeholders = ",".join("?" for _ in lote)
        for tabela in tabelas:
            linhas = conexao.execute(
                f"SELECT id_origem FROM {tabela} WHERE id_origem IN ({placeholders})",
                lote,
            )
            existentes.update(linha[0] for linha in linhas)
    return existentes


def _assinatura_legada(
    data_hora: object,
    placa: object,
    responsavel: object,
    cidade: object,
    km: object,
) -> tuple[object, ...]:
    texto_data = normalizar_texto(data_hora)
    for formato in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            texto_data = datetime.strptime(texto_data, formato).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            break
        except ValueError:
            pass
    try:
        quilometragem: object = converter_km(km)
    except ValueError:
        quilometragem = normalizar_texto(km)
    return (
        texto_data,
        normalizar_placa(placa),
        normalizar_nome(responsavel),
        normalizar_nome(cidade),
        quilometragem,
    )


def buscar_ids_legados_existentes(
    conexao: sqlite3.Connection,
    registros: list[RegistroTransformado],
    incluir_rejeitados: bool = False,
) -> set[str]:
    """Reconhece registros já gravados com o identificador anterior."""
    por_id: dict[str, list[RegistroTransformado]] = {}
    for registro in registros:
        legado = gerar_id_origem_legado(
            registro.data_hora_original, registro.placa_original
        )
        por_id.setdefault(legado, []).append(registro)
    existentes: set[str] = set()
    ids = sorted(por_id)
    for inicio in range(0, len(ids), 900):
        lote = ids[inicio:inicio + 900]
        placeholders = ",".join("?" for _ in lote)
        linhas = conexao.execute(
            f"""SELECT r.id_origem, r.data_hora, v.placa, m.nome, r.cidade,
            r.km, r.setor, v.modelo
            FROM registros AS r
            JOIN veiculos AS v ON v.id_veiculo = r.id_veiculo
            JOIN motoristas AS m ON m.id_motorista = r.id_motorista
            WHERE r.id_origem IN ({placeholders})""",
            lote,
        )
        armazenados = list(linhas)
        if incluir_rejeitados:
            linhas = conexao.execute(
                f"""SELECT id_origem, data_hora_original, placa, responsavel,
                cidade, km, setor, modelo FROM registros_rejeitados
                WHERE id_origem IN ({placeholders})""",
                lote,
            )
            armazenados.extend(linhas)
        for (
            id_origem, data_hora, placa, responsavel, cidade, km, setor, modelo
        ) in armazenados:
            assinatura = _assinatura_legada(
                data_hora, placa, responsavel, cidade, km
            )
            for registro in por_id[id_origem]:
                setor_compativel = (
                    not setor
                    or not registro.setor_original
                    or normalizar_nome(setor)
                    == normalizar_nome(registro.setor_original)
                )
                modelo_compativel = (
                    not modelo
                    or not registro.modelo_original
                    or normalizar_texto(modelo).casefold()
                    == normalizar_texto(registro.modelo_original).casefold()
                )
                if assinatura == _assinatura_legada(
                    registro.data_hora_original,
                    registro.placa_original,
                    registro.responsavel_original,
                    registro.cidade_original,
                    registro.km_original,
                ) and setor_compativel and modelo_compativel:
                    existentes.add(registro.id_origem)
    return existentes


def ler_registros_rejeitados(
    conexao: sqlite3.Connection, colunas: dict[str, str]
) -> list[RegistroTransformado]:
    """Reconstrói rejeições para nova validação em uma carga completa."""
    linhas = conexao.execute(
        """SELECT id_origem, data_hora_original, placa, responsavel, setor,
        cidade, km, modelo FROM registros_rejeitados"""
    ).fetchall()
    registros = []
    for (
        id_origem, timestamp, placa, responsavel, setor, cidade, km, modelo
    ) in linhas:
        valores = {
            "timestamp": timestamp,
            "responsavel": responsavel,
            "setor": setor,
            "cidade": cidade,
            "km": km,
            "modelo": modelo,
            "placa": placa,
        }
        resposta = {
            colunas[campo]: valor
            for campo, valor in valores.items()
            if campo in colunas
        }
        if "carro" in colunas and "placa" not in colunas:
            resposta[colunas["carro"]] = " ".join(
                valor for valor in (modelo or "", placa or "") if valor
            )
        registro = transformar_linha(resposta, colunas)
        registro.id_origem = id_origem
        registros.append(registro)
    return registros


def ler_registros_aceitos(conexao: sqlite3.Connection) -> list[RegistroTransformado]:
    """Lê registros aceitos para exportação, inclusive cargas anteriores."""
    linhas = conexao.execute(
        """SELECT r.id_origem, r.data_hora, v.placa, v.modelo, m.nome,
        r.setor, r.cidade, r.km
        FROM registros AS r
        JOIN veiculos AS v ON v.id_veiculo = r.id_veiculo
        JOIN motoristas AS m ON m.id_motorista = r.id_motorista
        WHERE r.rejeitado = 0
        AND NOT EXISTS (
            SELECT 1 FROM registros_rejeitados AS rejeitado
            WHERE rejeitado.id_origem = r.id_origem
        )
        ORDER BY r.data_hora, r.id_registro"""
    ).fetchall()
    return [
        RegistroTransformado(
            id_origem=id_origem,
            data_hora_original=data_hora,
            placa_original=placa,
            responsavel_original=responsavel,
            setor_original=setor or "",
            cidade_original=cidade or "",
            km_original=str(km),
            modelo_original=modelo or "",
            data_hora=data_hora,
            placa=placa,
            responsavel=responsavel,
            setor=setor or "",
            cidade=cidade or "",
            modelo=modelo or "",
            km=km,
        )
        for (
            id_origem, data_hora, placa, modelo, responsavel,
            setor, cidade, km,
        ) in linhas
    ]


def importar_relacao_excel(conexao: sqlite3.Connection, caminho: str) -> dict[str, int]:
    """Importa setores por responsável e modelos por placa da planilha de controle."""
    if not caminho:
        return {"motoristas": 0, "veiculos": 0}
    arquivo = Path(caminho)
    if not arquivo.exists():
        raise FileNotFoundError(f"Planilha de relação não encontrada: {arquivo}")

    from openpyxl import load_workbook

    planilha = load_workbook(arquivo, data_only=True).worksheets[0]
    cabecalhos: dict[str, int] = {}
    for linha in planilha.iter_rows():
        for indice, celula in enumerate(linha, start=1):
            chave = chave_texto(celula.value)
            if "respons" in chave:
                chave = "responsavel"
            if chave in {"placa", "modelo", "responsavel", "setor", "data", "km atual", "cidades"}:
                cabecalhos[chave] = indice
        if {"placa", "responsavel", "setor"} <= cabecalhos.keys():
            break

    motoristas = 0
    veiculos = 0
    obrigatorias = {"placa", "responsavel", "setor"}
    faltantes = obrigatorias - cabecalhos.keys()
    if faltantes:
        raise ValueError(
            "Colunas obrigatórias ausentes na planilha de relação: "
            + ", ".join(sorted(faltantes))
        )

    nomes_setores: dict[str, str] = {}
    veiculos_modelos: dict[str, str] = {}
    inicio = next(
        (linha_numero for linha_numero, linha in enumerate(planilha.iter_rows(), start=1)
         if {"placa", "responsavel", "setor"} <= {
             ("responsavel" if "respons" in chave_texto(celula.value) else chave_texto(celula.value))
             for celula in linha
             if celula.value is not None
         }),
        1,
    )
    for linha in range(inicio + 1, planilha.max_row + 1):
        responsavel = planilha.cell(linha, cabecalhos["responsavel"]).value
        setor = planilha.cell(linha, cabecalhos["setor"]).value
        placa = planilha.cell(linha, cabecalhos["placa"]).value
        modelo = planilha.cell(linha, cabecalhos["modelo"]).value if "modelo" in cabecalhos else None

        nome_responsavel = str(responsavel or "").strip()
        setor_texto = str(setor or "").strip()
        if nome_responsavel and nome_responsavel != "." and setor_texto and setor_texto != ".":
            nomes_setores[nome_responsavel] = setor_texto
        if placa:
            normalizada = normalizar_placa(placa)
            if modelo:
                veiculos_modelos[normalizada] = str(modelo).strip()

    for nome, setor in nomes_setores.items():
        nome_chave = chave_nome(nome)
        atual = conexao.execute(
            "SELECT id_motorista FROM motoristas WHERE nome_chave = ?", (nome_chave,)
        ).fetchone()
        if atual is None:
            conexao.execute(
                "INSERT INTO motoristas (nome, nome_chave, setor) VALUES (?, ?, ?)",
                (nome, nome_chave, setor),
            )
        else:
            conexao.execute(
                "UPDATE motoristas SET setor = ? WHERE id_motorista = ?",
                (setor, atual[0]),
            )
        motoristas += 1

    for placa, modelo in veiculos_modelos.items():
        atual = conexao.execute(
            "SELECT id_veiculo FROM veiculos WHERE placa = ?", (placa,)
        ).fetchone()
        if atual is None:
            conexao.execute(
                "INSERT INTO veiculos (placa, modelo) VALUES (?, ?)",
                (placa, modelo),
            )
        else:
            conexao.execute(
                "UPDATE veiculos SET modelo = ? WHERE id_veiculo = ?",
                (modelo, atual[0]),
            )
        veiculos += 1

    conexao.commit()
    return {"motoristas": motoristas, "veiculos": veiculos}


def completar_setores(conexao: sqlite3.Connection) -> dict[str, int]:
    """Preenche setores vazios usando o cadastro de motoristas."""
    cursor = conexao.execute(
        """UPDATE registros
        SET setor = (
            SELECT setor FROM motoristas
            WHERE motoristas.id_motorista = registros.id_motorista
        )
        WHERE (setor IS NULL OR TRIM(setor) IN ('', '.'))
        AND EXISTS (
            SELECT 1 FROM motoristas
            WHERE motoristas.id_motorista = registros.id_motorista
              AND setor IS NOT NULL AND TRIM(setor) NOT IN ('', '.')
        )"""
    )
    registros_atualizados = cursor.rowcount

    setores_motoristas = {
        chave_nome(nome): setor.strip()
        for nome, setor in conexao.execute(
            """SELECT nome, setor FROM motoristas
            WHERE setor IS NOT NULL AND TRIM(setor) NOT IN ('', '.')"""
        )
    }
    pendentes = conexao.execute(
        """SELECT id_origem, responsavel FROM registros_rejeitados
        WHERE setor IS NULL OR TRIM(setor) IN ('', '.')"""
    ).fetchall()
    atualizacoes = []
    for id_origem, responsavel in pendentes:
        setor = setores_motoristas.get(chave_nome(responsavel))
        if setor:
            atualizacoes.append((setor, id_origem))
    cursor = conexao.executemany(
        """UPDATE registros_rejeitados SET setor = ?
        WHERE id_origem = ? AND (setor IS NULL OR TRIM(setor) IN ('', '.'))""",
        atualizacoes,
    )
    rejeitados_atualizados = cursor.rowcount
    conexao.commit()
    return {
        "registros": registros_atualizados,
        "registros_rejeitados": rejeitados_atualizados,
    }


def fazer_backup(caminho: Path, pasta: Path = Path("backups")) -> Path:
    """Mantém uma cópia diária e somente os 14 backups mais recentes."""
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"frota_{datetime.now():%Y%m%d}.db"
    if not destino.exists():
        shutil.copy2(caminho, destino)
    backups = sorted(pasta.glob("frota_*.db"), key=lambda item: item.stat().st_mtime, reverse=True)
    for antigo in backups[14:]:
        antigo.unlink()
    return destino
