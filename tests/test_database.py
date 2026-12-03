import sqlite3

from openpyxl import Workbook

from frota_etl.database import importar_relacao_excel, inicializar
from frota_etl.load import carregar
from frota_etl.transform import transformar_linha
from frota_etl.settings import COLUNAS


def test_database_view_excludes_calculated_kilometers():
    conexao = sqlite3.connect(":memory:")

    inicializar(conexao)

    colunas = {
        linha[1]
        for linha in conexao.execute("PRAGMA table_info(vw_registros)")
    }
    assert colunas == {
        "placa", "modelo", "responsavel", "setor", "cidade", "km", "data_hora"
    }
    assert conexao.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'vw_registros_km'"
    ).fetchone() is None


def test_initialization_migrates_legacy_views_without_losing_data():
    conexao = sqlite3.connect(":memory:")
    conexao.executescript(
        """
        CREATE TABLE veiculos (
            id_veiculo INTEGER PRIMARY KEY, placa TEXT UNIQUE, modelo TEXT,
            ativo INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE motoristas (
            id_motorista INTEGER PRIMARY KEY, nome TEXT NOT NULL,
            nome_chave TEXT NOT NULL UNIQUE
        );
        CREATE TABLE registros (
            id_registro INTEGER PRIMARY KEY, id_origem TEXT NOT NULL UNIQUE,
            id_veiculo INTEGER NOT NULL, id_motorista INTEGER NOT NULL,
            km INTEGER NOT NULL, data_hora TEXT NOT NULL, cidade TEXT, setor TEXT
        );
        INSERT INTO veiculos VALUES (1, 'ABC1D23', 'Modelo Teste', 1);
        INSERT INTO motoristas VALUES (1, 'Pessoa Teste', 'pessoa teste');
        INSERT INTO registros VALUES
            (1, 'timestamp|ABC1D23', 1, 1, 100, '2026-11-18 10:00:00', 'Cidade Teste', 'Setor Teste');
        CREATE VIEW vw_registros_km AS
            SELECT km, km AS km_desde_anterior, km AS km_ate_proximo FROM registros;
        CREATE VIEW vw_registros AS
            SELECT km, km AS km_desde_anterior, km AS km_ate_proximo FROM registros;
        """
    )

    inicializar(conexao)

    colunas = {
        linha[1]
        for linha in conexao.execute("PRAGMA table_info(vw_registros)")
    }
    assert conexao.execute("SELECT COUNT(*) FROM registros").fetchone() == (1,)
    assert "setor" in {
        linha[1]
        for linha in conexao.execute("PRAGMA table_info(motoristas)")
    }
    assert colunas == {
        "placa", "modelo", "responsavel", "setor", "cidade", "km", "data_hora"
    }
    assert conexao.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'vw_registros_km'"
    ).fetchone() is None


def test_imports_responsible_sector_and_vehicle_model(tmp_path):
    arquivo = tmp_path / "relation.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Placa", "Modelo", "Responsável", "Setor"])
    sheet.append(["ABC1D23", "Modelo Teste", "Pessoa Teste", "Setor Teste"])
    workbook.save(arquivo)
    conexao = sqlite3.connect(":memory:")
    inicializar(conexao)

    resumo = importar_relacao_excel(conexao, str(arquivo))
    registro = transformar_linha(
        {
            "Carimbo de data/hora": "19/11/2026 10:00:00",
            "Responsável": "Pessoa Teste",
            "Cidade": "Cidade Teste",
            "Quilometragem": "123",
            "Carro": "ABC1D23",
        },
        COLUNAS,
    )
    carregar(conexao, [registro], auto_cadastrar_veiculo=True)

    assert resumo == {"motoristas": 1, "veiculos": 1}
    assert registro.setor == "Setor Teste"
    assert registro.modelo == "Modelo Teste"
    assert conexao.execute("SELECT modelo FROM veiculos").fetchone() == ("Modelo Teste",)

