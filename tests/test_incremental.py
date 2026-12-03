import sqlite3
from datetime import datetime

import pytest

from frota_etl.database import (
    buscar_ids_existentes,
    buscar_ids_legados_existentes,
    buscar_historico_posterior_km,
    buscar_referencias_km,
    gravar_marca_dagua,
    inicializar,
    ler_marca_dagua,
    ler_registros_rejeitados,
)
from frota_etl.load import carregar
from frota_etl.settings import COLUNAS
from frota_etl.transform import (
    MOTIVOS_REJEICAO_KM,
    RegistroTransformado,
    gerar_id_origem_legado,
    transformar_linha,
    validar_consistencia,
)


def _registro(timestamp, km, placa="ABC1D23"):
    data_original = datetime.strptime(
        timestamp, "%Y-%m-%d %H:%M:%S"
    ).strftime("%d/%m/%Y %H:%M:%S")
    return RegistroTransformado(
        id_origem=f"{timestamp}|{placa}",
        data_hora_original=data_original,
        placa_original=placa,
        responsavel_original="Pessoa Teste",
        setor_original="Setor Teste",
        cidade_original="Cidade Teste",
        km_original=str(km),
        modelo_original="Modelo Teste",
        data_hora=timestamp,
        placa=placa,
        responsavel="Pessoa Teste",
        setor="Setor Teste",
        cidade="Cidade Teste",
        modelo="Modelo Teste",
        km=km,
    )


def test_validates_mileage_against_last_database_record():
    coerente = _registro("2026-01-02 10:00:00", 100)
    validar_consistencia(
        [coerente], 3000, {"ABC1D23": (100, "2026-01-01 10:00:00")}
    )
    assert coerente.valido


def test_rejects_mileage_below_last_database_record():
    regressao = _registro("2026-01-02 10:00:00", 99)
    validar_consistencia(
        [regressao], 3000, {"ABC1D23": (100, "2026-01-01 10:00:00")}
    )
    assert regressao.motivo == (
        "km menor que o anterior (verifique também o registro anterior)"
    )


def test_rejects_mileage_jump_above_limit():
    salto = _registro("2026-01-02 10:00:00", 3101)
    validar_consistencia(
        [salto], 3000, {"ABC1D23": (100, "2026-01-01 10:00:00")}
    )
    assert salto.motivo == "salto suspeito de km"


def test_rejected_record_does_not_advance_reference():
    salto = _registro("2026-01-02 10:00:00", 5000)
    seguinte = _registro("2026-01-03 10:00:00", 200)

    validar_consistencia(
        [salto, seguinte], 3000, {"ABC1D23": (100, "2026-01-01 10:00:00")}
    )

    assert salto.motivo == "salto suspeito de km"
    assert seguinte.valido


def test_first_mileage_without_history_becomes_reference():
    primeiro = _registro("2026-01-02 10:00:00", 500)
    seguinte = _registro("2026-01-03 10:00:00", 600)
    regressao = _registro("2026-01-04 10:00:00", 550)

    validar_consistencia([primeiro, seguinte, regressao], 3000, {})

    assert primeiro.valido
    assert seguinte.valido
    assert regressao.motivo == (
        "km menor que o anterior (verifique também o registro anterior)"
    )


def test_backdated_row_rejects_later_accepted_mileage():
    conexao = sqlite3.connect(":memory:")
    conexao.execute("PRAGMA foreign_keys = ON")
    inicializar(conexao)
    posterior = _registro("2026-01-02 10:00:00", 18000)
    carregar(conexao, [posterior], auto_cadastrar_veiculo=True)
    retroativo = _registro("2026-01-01 10:00:00", 20000)

    referencias, historico = buscar_historico_posterior_km(
        conexao, [retroativo]
    )
    cadeia = [retroativo] + historico
    for registro in cadeia:
        if registro.motivo in MOTIVOS_REJEICAO_KM:
            registro.motivo = None
    validar_consistencia(cadeia, 3000, referencias)
    carregar(conexao, cadeia, auto_cadastrar_veiculo=True)

    assert conexao.execute(
        "SELECT rejeitado FROM registros WHERE id_origem = ?",
        (posterior.id_origem,),
    ).fetchone() == (1,)
    assert conexao.execute(
        "SELECT motivo FROM registros_rejeitados WHERE id_origem = ?",
        (posterior.id_origem,),
    ).fetchone() == (
        "km menor que o anterior (verifique também o registro anterior)",
    )
    assert conexao.execute(
        "SELECT COUNT(*) FROM registros WHERE id_origem = ?",
        (retroativo.id_origem,),
    ).fetchone() == (1,)


def test_backdated_row_recovers_km_rejection_but_not_other_rejections():
    conexao = sqlite3.connect(":memory:")
    conexao.execute("PRAGMA foreign_keys = ON")
    inicializar(conexao)
    anterior = _registro("2026-01-01 10:00:00", 100)
    carregar(conexao, [anterior], auto_cadastrar_veiculo=True)
    recuperavel = _registro("2026-01-03 10:00:00", 5000)
    recuperavel.placa_original = "ABC-1D23"
    recuperavel.motivo = "salto suspeito de km"
    permanente = _registro("2026-01-04 10:00:00", 6000)
    permanente.motivo = "placa inválida"
    carregar(
        conexao, [recuperavel, permanente], auto_cadastrar_veiculo=True
    )
    retroativo = _registro("2026-01-02 10:00:00", 2000)

    referencias, historico = buscar_historico_posterior_km(
        conexao, [retroativo]
    )
    cadeia = [retroativo] + historico
    for registro in cadeia:
        if registro.motivo in MOTIVOS_REJEICAO_KM:
            registro.motivo = None
    validar_consistencia(cadeia, 3000, referencias)
    carregar(conexao, cadeia, auto_cadastrar_veiculo=True)

    assert conexao.execute(
        "SELECT COUNT(*) FROM registros WHERE id_origem = ?",
        (recuperavel.id_origem,),
    ).fetchone() == (1,)
    assert conexao.execute(
        "SELECT COUNT(*) FROM registros_rejeitados WHERE id_origem = ?",
        (recuperavel.id_origem,),
    ).fetchone() == (0,)
    assert conexao.execute(
        "SELECT motivo FROM registros_rejeitados WHERE id_origem = ?",
        (permanente.id_origem,),
    ).fetchone() == ("placa inválida",)


def test_backdated_revalidation_rolls_back_with_watermark():
    conexao = sqlite3.connect(":memory:")
    conexao.execute("PRAGMA foreign_keys = ON")
    inicializar(conexao)
    posterior = _registro("2026-01-02 10:00:00", 18000)
    carregar(conexao, [posterior], auto_cadastrar_veiculo=True)
    retroativo = _registro("2026-01-01 10:00:00", 20000)
    referencias, historico = buscar_historico_posterior_km(
        conexao, [retroativo]
    )
    cadeia = [retroativo] + historico
    validar_consistencia(cadeia, 3000, referencias)
    conexao.execute(
        """CREATE TRIGGER falhar_marca_dagua
        BEFORE INSERT ON controle_carga
        BEGIN SELECT RAISE(ABORT, 'falha simulada'); END"""
    )

    with pytest.raises(sqlite3.IntegrityError, match="falha simulada"):
        carregar(
            conexao,
            cadeia,
            auto_cadastrar_veiculo=True,
            marca_dagua=("sheet:tab", 3, "stamp-3"),
        )

    assert conexao.execute(
        "SELECT rejeitado FROM registros WHERE id_origem = ?",
        (posterior.id_origem,),
    ).fetchone() == (0,)
    assert conexao.execute(
        "SELECT COUNT(*) FROM registros_rejeitados WHERE id_origem = ?",
        (posterior.id_origem,),
    ).fetchone() == (0,)
    assert conexao.execute(
        "SELECT COUNT(*) FROM registros WHERE id_origem = ?",
        (retroativo.id_origem,),
    ).fetchone() == (0,)


def test_reference_query_uses_date_before_record_id():
    conexao = sqlite3.connect(":memory:")
    inicializar(conexao)
    conexao.execute(
        "INSERT INTO veiculos (id_veiculo, placa, modelo) VALUES (1, ?, ?)",
        ("ABC1D23", "Modelo Teste"),
    )
    conexao.execute(
        "INSERT INTO motoristas (id_motorista, nome, nome_chave) VALUES (1, ?, ?)",
        ("Pessoa Teste", "pessoa teste"),
    )
    conexao.executemany(
        """INSERT INTO registros
        (id_registro, id_origem, id_veiculo, id_motorista, km, data_hora)
        VALUES (?, ?, 1, 1, ?, ?)""",
        [
            (100, "older-higher-id", 100, "2026-01-01 10:00:00"),
            (1, "newer-lower-id", 200, "2026-01-02 10:00:00"),
            (0, "after-first-new", 500, "2026-01-04 10:00:00"),
        ],
    )

    referencias = buscar_referencias_km(
        conexao, [_registro("2026-01-03 10:00:00", 250)]
    )

    assert referencias == {"ABC1D23": (200, "2026-01-02 10:00:00")}


def test_reference_ignores_accepted_record_with_rejected_id():
    conexao = sqlite3.connect(":memory:")
    inicializar(conexao)
    conexao.execute(
        "INSERT INTO veiculos (id_veiculo, placa, modelo) VALUES (1, ?, ?)",
        ("ABC1D23", "HB20"),
    )
    conexao.execute(
        "INSERT INTO motoristas (id_motorista, nome, nome_chave) VALUES (1, ?, ?)",
        ("Pessoa Teste", "pessoa teste"),
    )
    conexao.executemany(
        """INSERT INTO registros
        (id_origem, id_veiculo, id_motorista, km, data_hora)
        VALUES (?, 1, 1, ?, ?)""",
        [
            ("accepted-18000", 18000, "2026-11-26 10:58:13"),
            ("rejected-25000", 25000, "2026-11-26 10:58:44"),
        ],
    )
    conexao.execute(
        """INSERT INTO registros_rejeitados
        (id_origem, modelo, km, motivo)
        VALUES (?, 'HB20', '25000', 'salto suspeito de km')""",
        ("rejected-25000",),
    )

    referencias = buscar_referencias_km(
        conexao, [_registro("2026-12-03 10:44:31", 19000)]
    )

    assert referencias == {"ABC1D23": (18000, "2026-11-26 10:58:13")}


def test_watermark_insert_and_update():
    conexao = sqlite3.connect(":memory:")
    inicializar(conexao)
    assert ler_marca_dagua(conexao, "sheet:tab") is None

    gravar_marca_dagua(conexao, "sheet:tab", 10, "stamp-10")
    conexao.commit()
    assert ler_marca_dagua(conexao, "sheet:tab") == (10, "stamp-10")

    gravar_marca_dagua(conexao, "sheet:tab", 15, "stamp-15")
    conexao.commit()
    assert ler_marca_dagua(conexao, "sheet:tab") == (15, "stamp-15")


def test_existing_accepted_rows_and_rejections_are_selected_by_mode():
    conexao = sqlite3.connect(":memory:")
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
        VALUES (?, 1, 1, 100, '2026-01-01 10:00:00', 'Cidade Teste', 'Setor Teste')""",
        ("accepted",),
    )
    conexao.execute(
        """INSERT INTO registros_rejeitados
        (id_origem, responsavel, motivo) VALUES ('rejected', 'Pessoa Teste', 'teste')"""
    )

    assert buscar_ids_existentes(
        conexao, {"accepted", "rejected", "new"}
    ) == {"accepted"}
    assert buscar_ids_existentes(
        conexao, {"accepted", "rejected", "new"}, incluir_rejeitados=True
    ) == {"accepted", "rejected"}


def test_same_second_responses_with_different_values_are_both_loaded():
    conexao = sqlite3.connect(":memory:")
    conexao.execute("PRAGMA foreign_keys = ON")
    inicializar(conexao)
    respostas = [
        {
            "Carimbo de data/hora": "02/01/2026 10:00:00",
            "Responsável": "Pessoa A",
            "Cidade": "Cidade Teste",
            "Quilometragem": "100",
            "Carro": "ABC1D23",
        },
        {
            "Carimbo de data/hora": "02/01/2026 10:00:00",
            "Responsável": "Pessoa B",
            "Cidade": "Cidade Teste",
            "Quilometragem": "150",
            "Carro": "ABC1D23",
        },
    ]
    registros = [transformar_linha(resposta, COLUNAS) for resposta in respostas]

    resumo = carregar(
        conexao, registros, auto_cadastrar_veiculo=True
    )

    assert resumo["inseridos"] == 2
    assert conexao.execute(
        "SELECT COUNT(*) FROM registros"
    ).fetchone() == (2,)


def test_legacy_identity_matches_same_rows_but_not_same_second_collision():
    conexao = sqlite3.connect(":memory:")
    conexao.execute("PRAGMA foreign_keys = ON")
    inicializar(conexao)
    original = {
        "Carimbo de data/hora": "02/01/2026 10:00:00",
        "Responsável": "Pessoa Teste",
        "Cidade": "Cidade Teste",
        "Quilometragem": "100",
        "Carro": "ABC1D23",
    }
    legado = transformar_linha(original, COLUNAS)
    legado.id_origem = gerar_id_origem_legado(
        legado.data_hora_original, legado.placa_original
    )
    carregar(conexao, [legado], auto_cadastrar_veiculo=True)

    repetido = transformar_linha(original, COLUNAS)
    diferente = transformar_linha(
        {**original, "Responsável": "Outra Pessoa", "Quilometragem": "150"},
        COLUNAS,
    )
    different_city = transformar_linha(
        {**original, "Cidade": "Outra Cidade"}, COLUNAS
    )
    assert buscar_ids_legados_existentes(
        conexao, [repetido, diferente, different_city]
    ) == {repetido.id_origem}

    rejected_source = {
        **original,
        "Quilometragem": "inválido",
        "Carro": "DEF2G34",
    }
    rejeitado = transformar_linha(rejected_source, COLUNAS)
    rejeitado.id_origem = gerar_id_origem_legado(
        rejeitado.data_hora_original, rejeitado.placa_original
    )
    carregar(conexao, [rejeitado], auto_cadastrar_veiculo=True)
    rejeitado_repetido = transformar_linha(rejected_source, COLUNAS)
    assert buscar_ids_legados_existentes(
        conexao, [rejeitado_repetido], incluir_rejeitados=True
    ) == {rejeitado_repetido.id_origem}


def test_failed_load_rolls_back_records_and_watermark():
    conexao = sqlite3.connect(":memory:")
    conexao.execute("PRAGMA foreign_keys = ON")
    inicializar(conexao)
    conexao.execute(
        """CREATE TRIGGER falhar_marca_dagua
        BEFORE INSERT ON controle_carga
        BEGIN SELECT RAISE(ABORT, 'falha simulada'); END"""
    )
    registro = _registro("2026-01-02 10:00:00", 150)

    with pytest.raises(sqlite3.IntegrityError, match="falha simulada"):
        carregar(
            conexao,
            [registro],
            auto_cadastrar_veiculo=True,
            marca_dagua=("sheet:tab", 12, "stamp-12"),
        )

    assert conexao.execute("SELECT COUNT(*) FROM registros").fetchone() == (0,)
    assert conexao.execute("SELECT COUNT(*) FROM veiculos").fetchone() == (0,)
    assert ler_marca_dagua(conexao, "sheet:tab") is None


def test_complete_read_can_reprocess_and_remove_accepted_rejections():
    conexao = sqlite3.connect(":memory:")
    conexao.execute("PRAGMA foreign_keys = ON")
    inicializar(conexao)
    conexao.execute(
        """INSERT INTO registros_rejeitados
        (id_origem, data_hora_original, placa, responsavel, setor, cidade, km, modelo, motivo)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            "2026-01-02 10:00:00|ABC1D23",
            "02/01/2026 10:00:00",
            "ABC1D23",
            "Pessoa Teste",
            "Setor Teste",
            "Cidade Teste",
            "150",
            "Modelo Teste",
            "placa desconhecida",
        ),
    )
    conexao.execute(
        "INSERT INTO veiculos (placa, modelo) VALUES (?, ?)",
        ("ABC1D23", "Modelo Teste"),
    )

    registros = ler_registros_rejeitados(conexao, COLUNAS)
    carregar(conexao, registros, auto_cadastrar_veiculo=True)

    assert conexao.execute("SELECT COUNT(*) FROM registros").fetchone() == (1,)
    assert conexao.execute(
        "SELECT COUNT(*) FROM registros_rejeitados"
    ).fetchone() == (0,)
