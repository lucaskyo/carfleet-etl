from datetime import datetime
import sqlite3

import pandas as pd
import pytest
from openpyxl import Workbook, load_workbook

from frota_etl import main as app
from frota_etl.extract import ResultadoExtracao
from frota_etl.settings import Config, ler_config
from frota_etl.database import inicializar


def test_config_rejects_negative_km_jump_limit(monkeypatch):
    monkeypatch.setenv("LIMITE_SALTO_KM", "-1")

    with pytest.raises(ValueError, match="LIMITE_SALTO_KM"):
        ler_config()


def test_config_accepts_zero_km_jump_limit(monkeypatch):
    monkeypatch.setenv("LIMITE_SALTO_KM", "0")

    assert ler_config().limite_salto_km == 0


def _reject_database_connection(database_path: object) -> None:
    if database_path is None:
        raise AssertionError("database path was not configured")
    raise AssertionError("dry-run opened database")


def _empty_source(*args: object, **kwargs: object) -> ResultadoExtracao:
    if len(args) != 4:
        raise AssertionError("unexpected extraction arguments")
    if kwargs.get("completo") is not False:
        raise AssertionError("unexpected full-read mode")
    return ResultadoExtracao(
        dados=pd.DataFrame(),
        total_linhas=1,
        linha_inicial=None,
        linha_final=None,
        ultimo_carimbo="Carimbo de data/hora",
    )


def test_dry_run_does_not_create_database_or_backups(tmp_path, monkeypatch):
    database = tmp_path / "data" / "fleet.sqlite"
    config = Config(
        google_credenciais="unused.json",
        google_sheet_id="test-sheet",
        google_aba="",
        db_path=database,
        limite_salto_km=3000,
        auto_cadastrar_veiculo=True,
        excel_relacao="",
        excel_destino="",
        margem_linhas=50,
    )
    monkeypatch.setattr(app, "configurar_logging", lambda: None)
    monkeypatch.setattr(app, "ler_config", lambda: config)
    monkeypatch.setattr(app, "extrair_planilha", _empty_source)
    monkeypatch.setattr(app, "conectar", _reject_database_connection)

    assert app.executar(dry_run=True, exportar_excel=False) == 0
    assert not database.exists()
    assert not (tmp_path / "backups").exists()


def test_export_flag_exports_accepted_database_rows_when_source_has_no_new_rows(
    tmp_path, monkeypatch
):
    database = tmp_path / "fleet.sqlite"
    conexao = sqlite3.connect(database)
    inicializar(conexao)
    conexao.execute(
        "INSERT INTO veiculos (placa, modelo) VALUES (?, ?)",
        ("ABC1D23", "Modelo Teste"),
    )
    conexao.execute(
        "INSERT INTO motoristas (nome, nome_chave, setor) VALUES (?, ?, ?)",
        ("Pessoa Teste", "pessoa teste", "Setor Teste"),
    )
    conexao.execute(
        """INSERT INTO registros
        (id_origem, id_veiculo, id_motorista, km, data_hora, cidade, setor)
        VALUES ('aceito', 1, 1, 123, '2026-01-02 10:00:00', 'Cidade Teste',
                'Setor Teste')"""
    )
    conexao.execute(
        """INSERT INTO registros_rejeitados
        (id_origem, data_hora_original, placa, responsavel, km, modelo, motivo)
        VALUES ('rejeitado', '02/01/2026 10:00:00', 'ABC1D23', 'Pessoa Teste',
                '456', 'Modelo Teste', 'teste')"""
    )
    conexao.commit()
    conexao.close()
    arquivo = tmp_path / "controle.xlsx"
    workbook = Workbook()
    workbook.active.append(
        ["Data", "Placa", "Modelo", "Responsável", "Setor", "KM Atual", "Cidades"]
    )
    workbook.save(arquivo)
    config = Config(
        google_credenciais="unused.json",
        google_sheet_id="test-sheet",
        google_aba="",
        db_path=database,
        limite_salto_km=3000,
        auto_cadastrar_veiculo=True,
        excel_relacao="",
        excel_destino=str(arquivo),
        margem_linhas=50,
    )

    monkeypatch.setattr(app, "configurar_logging", lambda: None)
    monkeypatch.setattr(app, "ler_config", lambda: config)
    monkeypatch.setattr(app, "fazer_backup", lambda *_: None)
    monkeypatch.setattr(app, "extrair_planilha", _empty_source)

    assert app.executar(dry_run=False, exportar_excel=True) == 0
    assert app.executar(dry_run=False, exportar_excel=True) == 0

    atualizado = load_workbook(arquivo, data_only=True).active
    assert [atualizado.cell(2, coluna).value for coluna in range(1, 8)] == [
        datetime(2026, 1, 2, 10, 0),
        "ABC1D23",
        "Modelo Teste",
        "Pessoa Teste",
        "Setor Teste",
        123,
        "Cidade Teste",
    ]
    assert atualizado.max_row == 2


def test_margin_rows_already_accepted_or_rejected_are_not_validated(
    tmp_path, monkeypatch
):
    conexao = sqlite3.connect(":memory:")
    inicializar(conexao)
    conexao.execute(
        "INSERT INTO veiculos (placa, modelo) VALUES (?, ?)",
        ("ABC1D23", "Modelo Teste"),
    )
    conexao.execute(
        "INSERT INTO motoristas (nome, nome_chave) VALUES (?, ?)",
        ("Pessoa Teste", "pessoa teste"),
    )
    conexao.execute(
        """INSERT INTO registros
        (id_origem, id_veiculo, id_motorista, km, data_hora, cidade)
        VALUES (?, 1, 1, 100, '2026-01-01 10:00:00', 'Cidade Teste')""",
        ("01/01/2026 10:00:00|ABC1D23",),
    )
    conexao.execute(
        """INSERT INTO registros_rejeitados
        (id_origem, data_hora_original, placa, responsavel, cidade, km, motivo)
        VALUES (?, '02/01/2026 10:00:00', 'ABC1D23', 'Pessoa Teste',
                'Cidade Teste', '150', 'rejeição anterior')""",
        ("02/01/2026 10:00:00|ABC1D23",),
    )

    config = Config(
        google_credenciais="unused.json",
        google_sheet_id="test-sheet",
        google_aba="",
        db_path=tmp_path / "fleet.sqlite",
        limite_salto_km=3000,
        auto_cadastrar_veiculo=True,
        excel_relacao="",
        excel_destino="",
        margem_linhas=50,
    )
    dados = pd.DataFrame(
        [
            {
                "Carimbo de data/hora": "01/01/2026 10:00:00",
                "Responsável": "Pessoa Teste",
                "Cidade": "Cidade Teste",
                "Quilometragem": "100",
                "Carro": "Modelo Teste ABC-1D23",
            },
            {
                "Carimbo de data/hora": "02/01/2026 10:00:00",
                "Responsável": "Pessoa Teste",
                "Cidade": "Cidade Teste",
                "Quilometragem": "150",
                "Carro": "Modelo Teste ABC-1D23",
            },
        ]
    )
    resultado = ResultadoExtracao(
        dados=dados,
        total_linhas=3,
        linha_inicial=2,
        linha_final=3,
        ultimo_carimbo="02/01/2026 10:00:00",
    )
    registros_validados = []

    def fake_connect(caminho):
        assert caminho == config.db_path
        return conexao

    def ignore_call(*args, **kwargs):
        return args, kwargs

    def fake_extract(*args, **kwargs):
        assert len(args) == 4
        assert kwargs.get("completo") is False
        return resultado

    def capture_validation(registros, limite_salto_km, referencias):
        assert limite_salto_km == config.limite_salto_km
        assert referencias == {}
        registros_validados.extend(registros)

    monkeypatch.setattr(app, "configurar_logging", lambda: None)
    monkeypatch.setattr(app, "ler_config", lambda: config)
    monkeypatch.setattr(app, "conectar", fake_connect)
    monkeypatch.setattr(app, "fazer_backup", ignore_call)
    monkeypatch.setattr(app, "importar_relacao_excel", ignore_call)
    monkeypatch.setattr(app, "extrair_planilha", fake_extract)
    monkeypatch.setattr(app, "validar_consistencia", capture_validation)

    assert app.executar(dry_run=False, exportar_excel=False) == 0
    assert registros_validados == []


def test_execution_rechecks_later_km_after_backdated_sheet_row(
    tmp_path, monkeypatch
):
    database = tmp_path / "fleet.sqlite"
    conexao = app.conectar(database)
    inicializar(conexao)
    conexao.execute(
        "INSERT INTO veiculos (placa, modelo) VALUES (?, ?)",
        ("ABC1D23", "Modelo Teste"),
    )
    conexao.execute(
        "INSERT INTO motoristas (nome, nome_chave) VALUES (?, ?)",
        ("Pessoa Teste", "pessoa teste"),
    )
    conexao.execute(
        """INSERT INTO registros
        (id_origem, id_veiculo, id_motorista, km, data_hora)
        VALUES ('later', 1, 1, 18000, '2026-01-02 10:00:00')"""
    )
    conexao.commit()
    conexao.close()
    config = Config(
        google_credenciais="unused.json",
        google_sheet_id="test-sheet",
        google_aba="",
        db_path=database,
        limite_salto_km=3000,
        auto_cadastrar_veiculo=True,
        excel_relacao="",
        excel_destino="",
        margem_linhas=50,
    )
    resultado = ResultadoExtracao(
        dados=pd.DataFrame(
            [
                {
                    "Carimbo de data/hora": "01/01/2026 10:00:00",
                    "Responsável": "Pessoa Teste",
                    "Cidade": "Cidade Teste",
                    "Quilometragem": "20000",
                    "Carro": "ABC1D23",
                }
            ]
        ),
        total_linhas=2,
        linha_inicial=2,
        linha_final=2,
        ultimo_carimbo="01/01/2026 10:00:00",
    )
    monkeypatch.setattr(app, "configurar_logging", lambda: None)
    monkeypatch.setattr(app, "ler_config", lambda: config)
    monkeypatch.setattr(app, "fazer_backup", lambda *_: None)
    monkeypatch.setattr(app, "extrair_planilha", lambda *args, **kwargs: resultado)

    assert app.executar(dry_run=False, exportar_excel=False) == 0

    conexao = sqlite3.connect(database)
    assert conexao.execute(
        "SELECT rejeitado FROM registros WHERE id_origem = 'later'"
    ).fetchone() == (1,)
    assert conexao.execute(
        "SELECT motivo FROM registros_rejeitados WHERE id_origem = 'later'"
    ).fetchone() == (
        "km menor que o anterior (verifique também o registro anterior)",
    )
    assert conexao.execute(
        "SELECT COUNT(*) FROM registros WHERE data_hora = '2026-01-01 10:00:00'"
    ).fetchone() == (1,)
    conexao.close()


def test_dry_run_does_not_apply_backfill_reclassification(tmp_path, monkeypatch):
    database = tmp_path / "fleet.sqlite"
    conexao = app.conectar(database)
    inicializar(conexao)
    conexao.execute(
        "INSERT INTO veiculos (placa, modelo) VALUES (?, ?)",
        ("ABC1D23", "Modelo Teste"),
    )
    conexao.execute(
        "INSERT INTO motoristas (nome, nome_chave) VALUES (?, ?)",
        ("Pessoa Teste", "pessoa teste"),
    )
    conexao.execute(
        """INSERT INTO registros
        (id_origem, id_veiculo, id_motorista, km, data_hora)
        VALUES ('later', 1, 1, 18000, '2026-01-02 10:00:00')"""
    )
    conexao.commit()
    conexao.close()
    config = Config(
        google_credenciais="unused.json",
        google_sheet_id="test-sheet",
        google_aba="",
        db_path=database,
        limite_salto_km=3000,
        auto_cadastrar_veiculo=True,
        excel_relacao="",
        excel_destino="",
        margem_linhas=50,
    )
    resultado = ResultadoExtracao(
        dados=pd.DataFrame(
            [
                {
                    "Carimbo de data/hora": "01/01/2026 10:00:00",
                    "Responsável": "Pessoa Teste",
                    "Cidade": "Cidade Teste",
                    "Quilometragem": "20000",
                    "Carro": "ABC1D23",
                }
            ]
        ),
        total_linhas=2,
        linha_inicial=2,
        linha_final=2,
        ultimo_carimbo="01/01/2026 10:00:00",
    )
    monkeypatch.setattr(app, "configurar_logging", lambda: None)
    monkeypatch.setattr(app, "ler_config", lambda: config)
    monkeypatch.setattr(app, "extrair_planilha", lambda *args, **kwargs: resultado)

    assert app.executar(dry_run=True, exportar_excel=False) == 0

    conexao = sqlite3.connect(database)
    assert conexao.execute(
        "SELECT rejeitado FROM registros WHERE id_origem = 'later'"
    ).fetchone() == (0,)
    assert conexao.execute(
        "SELECT COUNT(*) FROM registros_rejeitados WHERE id_origem = 'later'"
    ).fetchone() == (0,)
    assert conexao.execute(
        "SELECT COUNT(*) FROM registros WHERE data_hora = '2026-01-01 10:00:00'"
    ).fetchone() == (0,)
    conexao.close()
