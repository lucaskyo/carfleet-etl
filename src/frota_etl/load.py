"""Carga transacional de registros aceitos e rejeitados."""

import logging
import sqlite3
from collections import Counter

from .database import gravar_marca_dagua
from .transform import RegistroTransformado, chave_nome


def _gravar_rejeicao(
    conexao: sqlite3.Connection,
    item: RegistroTransformado,
    resumo: dict[str, object],
    setores_motoristas: dict[str, str | None],
) -> None:
    """Grava a rejeição com o setor cadastrado quando disponível."""
    setor = item.setor or item.setor_original
    if setor.strip() == ".":
        setor = ""
    responsavel = item.responsavel or item.responsavel_original
    nome_chave = chave_nome(responsavel)
    if nome_chave:
        if nome_chave not in setores_motoristas:
            motorista = conexao.execute(
                "SELECT setor FROM motoristas WHERE nome_chave = ?",
                (nome_chave,),
            ).fetchone()
            setores_motoristas[nome_chave] = (
                motorista[0] if motorista and motorista[0] else None
            )
        setor_cadastrado = setores_motoristas[nome_chave]
        if setor_cadastrado and setor_cadastrado.strip() != ".":
            setor = setor_cadastrado
    item.setor = setor
    conexao.execute(
        "UPDATE registros SET rejeitado = 1 WHERE id_origem = ?",
        (item.id_origem,),
    )
    cursor = conexao.execute(
        """INSERT OR IGNORE INTO registros_rejeitados
        (id_origem, data_hora_original, placa, responsavel, setor,
         cidade, km, modelo, motivo)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (item.id_origem, item.data_hora_original, item.placa_original,
         item.responsavel_original, setor, item.cidade_original,
         item.km_original, item.modelo_original, item.motivo),
    )
    if cursor.rowcount:
        resumo["rejeitados"][item.motivo] += 1  # type: ignore[index]


def carregar(
    conexao: sqlite3.Connection,
    registros: list[RegistroTransformado],
    auto_cadastrar_veiculo: bool,
    marca_dagua: tuple[str, int, str] | None = None,
    ids_reavaliados: set[str] | None = None,
) -> dict[str, object]:
    """Carrega tudo em uma transação para evitar cargas parciais."""
    resumo: dict[str, object] = {
        "inseridos": 0, "ignorados": 0, "veiculos_novos": 0,
        "motoristas_novos": 0, "rejeitados": Counter(),
    }
    setores_motoristas: dict[str, str | None] = {}
    ids_reavaliados = ids_reavaliados or set()
    try:
        for item in registros:
            if not item.valido:
                _gravar_rejeicao(conexao, item, resumo, setores_motoristas)
                continue
            if item.setor.strip() == ".":
                item.setor = ""
            if not auto_cadastrar_veiculo and not conexao.execute(
                "SELECT 1 FROM veiculos WHERE placa = ?", (item.placa,)
            ).fetchone():
                item.motivo = "placa desconhecida e autocadastro desativado"
                _gravar_rejeicao(conexao, item, resumo, setores_motoristas)
                continue
            veiculo = conexao.execute(
                "SELECT id_veiculo, modelo FROM veiculos WHERE placa = ?", (item.placa,)
            ).fetchone()
            if veiculo is None:
                cursor = conexao.execute(
                    "INSERT INTO veiculos (placa, modelo) VALUES (?, ?)",
                    (item.placa, item.modelo or None),
                )
                id_veiculo = cursor.lastrowid
                resumo["veiculos_novos"] += 1
            else:
                id_veiculo = veiculo[0]
                if not item.modelo and veiculo[1]:
                    item.modelo = veiculo[1]
                if item.modelo and not veiculo[1]:
                    conexao.execute(
                        "UPDATE veiculos SET modelo = ? WHERE id_veiculo = ?",
                        (item.modelo, id_veiculo),
                    )
                elif item.modelo and veiculo[1] and item.modelo != veiculo[1]:
                    logging.getLogger(__name__).warning(
                        "Modelo diferente para %s: mantendo '%s' e ignorando '%s'",
                        item.placa, veiculo[1], item.modelo,
                    )
            nome_chave = chave_nome(item.responsavel)
            motorista = conexao.execute(
                "SELECT id_motorista, setor FROM motoristas WHERE nome_chave = ?",
                (nome_chave,),
            ).fetchone()
            if motorista is None:
                cursor = conexao.execute(
                    "INSERT INTO motoristas (nome, nome_chave, setor) VALUES (?, ?, ?)",
                    (item.responsavel, nome_chave, item.setor or None),
                )
                id_motorista = cursor.lastrowid
                setores_motoristas[nome_chave] = (
                    item.setor if item.setor and item.setor != "." else None
                )
                resumo["motoristas_novos"] += 1
            else:
                id_motorista = motorista[0]
                setor_cadastrado = (
                    motorista[1]
                    if motorista[1] and motorista[1].strip() != "."
                    else None
                )
                if setor_cadastrado:
                    item.setor = setor_cadastrado
                    setores_motoristas[nome_chave] = setor_cadastrado
                elif item.setor:
                    conexao.execute(
                        "UPDATE motoristas SET setor = ? WHERE id_motorista = ?",
                        (item.setor, id_motorista),
                    )
                    setores_motoristas[nome_chave] = item.setor
                else:
                    setores_motoristas[nome_chave] = None
            cursor = conexao.execute(
                """INSERT OR IGNORE INTO registros
                (id_origem, id_veiculo, id_motorista, km, data_hora, cidade, setor)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (item.id_origem, id_veiculo, id_motorista, item.km,
                 item.data_hora, item.cidade, item.setor),
            )
            if cursor.rowcount:
                resumo["inseridos"] += 1
            elif item.id_origem not in ids_reavaliados:
                resumo["ignorados"] += 1
            conexao.execute(
                "UPDATE registros SET rejeitado = 0 WHERE id_origem = ?",
                (item.id_origem,),
            )
            conexao.execute(
                "DELETE FROM registros_rejeitados WHERE id_origem = ?",
                (item.id_origem,),
            )
        if marca_dagua is not None:
            gravar_marca_dagua(conexao, *marca_dagua)
        conexao.commit()
        return resumo
    except Exception:
        conexao.rollback()
        raise
