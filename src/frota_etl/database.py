"""Persistencia SQLite e backups."""

import shutil
import sqlite3
import unicodedata
from datetime import datetime
from pathlib import Path

from .transform import chave_nome, normalizar_placa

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
    setor TEXT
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
    registrado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
DROP VIEW IF EXISTS vw_registros_km;
DROP VIEW IF EXISTS vw_registros;
CREATE VIEW vw_registros AS
    SELECT
        v.placa,
        v.modelo,
        m.nome AS responsavel,
        r.setor,
        r.cidade,
        r.km,
        r.data_hora
    FROM registros AS r
    JOIN veiculos AS v ON v.id_veiculo = r.id_veiculo
    JOIN motoristas AS m ON m.id_motorista = r.id_motorista;
"""


def conectar(caminho: Path) -> sqlite3.Connection:
    """Abre o banco e ativa chaves estrangeiras."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conexao = sqlite3.connect(caminho)
    conexao.execute("PRAGMA foreign_keys = ON")
    return conexao


def inicializar(conexao: sqlite3.Connection) -> None:
    """Cria tabelas e a view sem apagar dados existentes."""
    conexao.executescript(SCHEMA)
    colunas_motoristas = {
        linha[1] for linha in conexao.execute("PRAGMA table_info(motoristas)")
    }
    if "setor" not in colunas_motoristas:
        conexao.execute("ALTER TABLE motoristas ADD COLUMN setor TEXT")
    conexao.commit()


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

        if responsavel and setor:
            nomes_setores[str(responsavel).strip()] = str(setor).strip()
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
