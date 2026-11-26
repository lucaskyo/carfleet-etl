import pandas as pd

from frota_etl import main as app
from frota_etl.settings import Config


def _reject_database_connection(database_path: object) -> None:
    if database_path is None:
        raise AssertionError("database path was not configured")
    raise AssertionError("dry-run opened database")


def _empty_source(*args: object) -> pd.DataFrame:
    if len(args) != 4:
        raise AssertionError("unexpected extraction arguments")
    return pd.DataFrame()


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
    )
    monkeypatch.setattr(app, "configurar_logging", lambda: None)
    monkeypatch.setattr(app, "ler_config", lambda: config)
    monkeypatch.setattr(app, "extrair_planilha", _empty_source)
    monkeypatch.setattr(app, "conectar", _reject_database_connection)

    assert app.executar(dry_run=True, exportar_excel=False) == 0
    assert not database.exists()
    assert not (tmp_path / "backups").exists()
