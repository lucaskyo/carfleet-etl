import sqlite3

from openpyxl import Workbook

from frota_etl.database import (
    atualizar_view_registros,
    completar_setores,
    importar_relacao_excel,
    inicializar,
)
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
        "placa", "modelo", "responsavel", "setor", "cidade", "km", "data_hora",
        "rejeitado",
    }
    assert conexao.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'vw_registros_km'"
    ).fetchone() is None


def test_view_sorts_accepted_and_rejected_rows_oldest_first():
    conexao = sqlite3.connect(":memory:")
    inicializar(conexao)
    conexao.execute(
        "INSERT INTO veiculos (placa, modelo) VALUES ('ABC1D23', 'Modelo Teste')"
    )
    conexao.execute(
        "INSERT INTO motoristas (nome, nome_chave) VALUES ('Pessoa Teste', 'pessoa teste')"
    )
    conexao.executemany(
        """INSERT INTO registros
        (id_origem, id_veiculo, id_motorista, km, data_hora)
        VALUES (?, 1, 1, ?, ?)""",
        [
            ("accepted-1", 100, "2026-01-01 10:00:00"),
            ("accepted-2", 200, "2026-01-02 10:00:00"),
        ],
    )
    conexao.executemany(
        """INSERT INTO registros_rejeitados
        (id_origem, data_hora_original, placa, responsavel, km, modelo, motivo)
        VALUES (?, ?, 'ABC1D23', 'Pessoa Teste', 'inválido', 'Modelo Teste', 'teste')""",
        [
            ("rejected-1", "01/01/2026 09:00:00"),
            ("rejected-2", "02/01/2026 12:00:00"),
            ("rejected-invalid-date", "31/02/2026 10:00:00"),
        ],
    )
    registros_antes = conexao.execute(
        "SELECT * FROM registros ORDER BY id_registro"
    ).fetchall()
    rejeitados_antes = conexao.execute(
        "SELECT * FROM registros_rejeitados ORDER BY id_rejeitado"
    ).fetchall()

    atualizar_view_registros(conexao)

    assert conexao.execute(
        "SELECT data_hora, rejeitado FROM vw_registros"
    ).fetchall() == [
        ("01/01/2026 09:00:00", 1),
        ("2026-01-01 10:00:00", 0),
        ("2026-01-02 10:00:00", 0),
        ("02/01/2026 12:00:00", 1),
        ("31/02/2026 10:00:00", 1),
    ]
    assert conexao.execute(
        "SELECT * FROM registros ORDER BY id_registro"
    ).fetchall() == registros_antes
    assert conexao.execute(
        "SELECT * FROM registros_rejeitados ORDER BY id_rejeitado"
    ).fetchall() == rejeitados_antes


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
        CREATE TABLE registros_rejeitados (
            id_rejeitado INTEGER PRIMARY KEY, id_origem TEXT NOT NULL UNIQUE,
            data_hora_original TEXT, placa TEXT, responsavel TEXT, setor TEXT,
            cidade TEXT, km TEXT, modelo TEXT, motivo TEXT NOT NULL,
            registrado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        );
        INSERT INTO veiculos VALUES (1, 'ABC1D23', 'Modelo Teste', 1);
        INSERT INTO motoristas VALUES (1, 'Pessoa Teste', 'pessoa teste');
        INSERT INTO registros VALUES
            (1, 'timestamp|ABC1D23', 1, 1, 100, '2026-11-18 10:00:00', 'Cidade Teste', 'Setor Teste');
        INSERT INTO registros VALUES
            (2, 'timestamp2|ABC1D23', 1, 1, 150, '2026-11-19 10:00:00', 'Cidade Teste', 'Setor Teste');
        INSERT INTO registros_rejeitados
            (id_origem, data_hora_original, placa, responsavel, setor, cidade,
             km, modelo, motivo)
        VALUES
            ('timestamp|ABC1D23', '18/11/2026 10:00:00', 'ABC1D23',
             'Pessoa Teste', 'Setor Teste', 'Cidade Teste', '100',
             'Modelo Teste', 'duplicado rejeitado'),
            ('rejected-only', '20/11/2026 10:00:00', 'DEF2G34',
             'Outra Pessoa', 'Outro Setor', 'Outra Cidade', 'inválido',
             'Outro Modelo', 'km inválido');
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
    assert conexao.execute("SELECT COUNT(*) FROM registros").fetchone() == (2,)
    assert "setor" in {
        linha[1]
        for linha in conexao.execute("PRAGMA table_info(motoristas)")
    }
    assert colunas == {
        "placa", "modelo", "responsavel", "setor", "cidade", "km", "data_hora",
        "rejeitado",
    }
    assert set(conexao.execute(
        "SELECT km, rejeitado FROM vw_registros"
    )) == {(100, 1), (150, 0), ("inválido", 1)}
    assert set(conexao.execute(
        "SELECT rejeitado FROM registros_rejeitados"
    )) == {(1,), (1,)}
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


def test_load_marks_accepted_and_rejected_rows():
    conexao = sqlite3.connect(":memory:")
    inicializar(conexao)
    aceito = transformar_linha(
        {
            "Carimbo de data/hora": "19/11/2026 10:00:00",
            "Responsável": "Pessoa Teste",
            "Cidade": "Cidade Teste",
            "Quilometragem": "123",
            "Carro": "ABC1D23",
        },
        COLUNAS,
    )
    rejeitado = transformar_linha(
        {
            "Carimbo de data/hora": "19/11/2026 11:00:00",
            "Responsável": "Pessoa Teste",
            "Cidade": "Cidade Teste",
            "Quilometragem": "456",
            "Carro": "ABC1D23",
        },
        COLUNAS,
    )
    rejeitado.motivo = "km inválido para o teste"

    carregar(conexao, [aceito, rejeitado], auto_cadastrar_veiculo=True)

    assert conexao.execute(
        "SELECT rejeitado FROM registros WHERE id_origem = ?",
        (aceito.id_origem,),
    ).fetchone() == (0,)
    assert conexao.execute(
        "SELECT rejeitado FROM registros_rejeitados WHERE id_origem = ?",
        (rejeitado.id_origem,),
    ).fetchone() == (1,)
    assert set(conexao.execute(
        "SELECT km, rejeitado FROM vw_registros"
    )) == {(123, 0), ("456", 1)}


def test_rejected_rows_use_registered_sector_or_form_sector():
    conexao = sqlite3.connect(":memory:")
    inicializar(conexao)
    conexao.execute(
        "INSERT INTO motoristas (nome, nome_chave, setor) VALUES (?, ?, ?)",
        ("Pessoa Teste", "pessoa teste", "Operações"),
    )
    rejeitado_com_cadastro = transformar_linha(
        {
            "Carimbo de data/hora": "19/11/2026 12:00:00",
            "Responsável": "Pessoa Teste",
            "Setor": "",
            "Cidade": "Cidade Teste",
            "Quilometragem": "inválido",
            "Carro": "ABC1D23",
        },
        COLUNAS,
    )
    rejeitado_com_setor_form = transformar_linha(
        {
            "Carimbo de data/hora": "19/11/2026 12:01:00",
            "Responsável": "Outra Pessoa",
            "Setor": "Setor do Formulário",
            "Cidade": "Cidade Teste",
            "Quilometragem": "inválido",
            "Carro": "ABC1D23",
        },
        COLUNAS,
    )

    carregar(
        conexao,
        [rejeitado_com_cadastro, rejeitado_com_setor_form],
        auto_cadastrar_veiculo=True,
    )

    setores = dict(conexao.execute(
        "SELECT responsavel, setor FROM registros_rejeitados"
    ))
    assert setores == {
        "Pessoa Teste": "Operações",
        "Outra Pessoa": "Setor do Formulário",
    }


def test_completar_setores_fills_only_missing_values_from_driver_catalog():
    conexao = sqlite3.connect(":memory:")
    inicializar(conexao)
    conexao.executemany(
        "INSERT INTO veiculos (placa, modelo) VALUES (?, ?)",
        [("ABC1D23", "Modelo A"), ("DEF2G34", "Modelo B")],
    )
    conexao.executemany(
        "INSERT INTO motoristas (nome, nome_chave, setor) VALUES (?, ?, ?)",
        [
            ("Pessoa Teste", "pessoa teste", "Operações"),
            ("Outra Pessoa", "outra pessoa", "."),
        ],
    )
    conexao.executemany(
        """INSERT INTO registros
        (id_origem, id_veiculo, id_motorista, km, data_hora, setor)
        VALUES (?, ?, ?, 100, '2026-11-19 10:00:00', ?)""",
        [
            ("accepted-fill", 1, 1, None),
            ("accepted-placeholder", 2, 2, None),
        ],
    )
    conexao.executemany(
        """INSERT INTO registros_rejeitados
        (id_origem, responsavel, setor, motivo)
        VALUES (?, ?, NULL, 'teste')""",
        [
            ("rejected-fill", "Pessoa Teste"),
            ("rejected-placeholder", "Outra Pessoa"),
        ],
    )

    resumo = completar_setores(conexao)

    assert resumo == {"registros": 1, "registros_rejeitados": 1}
    assert conexao.execute(
        "SELECT setor FROM registros WHERE id_origem = 'accepted-fill'"
    ).fetchone() == ("Operações",)
    assert conexao.execute(
        "SELECT setor FROM registros WHERE id_origem = 'accepted-placeholder'"
    ).fetchone() == (None,)
    assert conexao.execute(
        "SELECT setor FROM registros_rejeitados WHERE id_origem = 'rejected-fill'"
    ).fetchone() == ("Operações",)
    assert conexao.execute(
        "SELECT setor FROM registros_rejeitados WHERE id_origem = 'rejected-placeholder'"
    ).fetchone() == (None,)

