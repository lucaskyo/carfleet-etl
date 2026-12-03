from datetime import datetime

import pytest

from frota_etl.transform import (
    chave_nome,
    converter_km,
    gerar_id_origem,
    normalizar_nome,
    normalizar_placa,
    parse_data,
    separar_veiculo,
    transformar_linha,
    validar_placa,
)


def test_normaliza_nome_com_preposicoes():
    assert normalizar_nome("  pessoa   DA silva e souza ") == "Pessoa da Silva e Souza"
    assert chave_nome("Pessoa de Exemplo") == "pessoa de exemplo"


@pytest.mark.parametrize("placa", ["ABC1234", "ABC1D23", "abc-1d23", "ABC 1234"])
def test_placas_validas(placa):
    assert validar_placa(placa)
    assert normalizar_placa(placa) in {"ABC1234", "ABC1D23"}


@pytest.mark.parametrize("placa", ["AB12345", "ABCD123", "ABC12", "AB-12-34"])
def test_placas_invalidas(placa):
    assert not validar_placa(placa)


def test_converte_km():
    assert converter_km("12.345") == 12345
    assert converter_km("0") == 0
    with pytest.raises(ValueError):
        converter_km("12,5")


def test_parse_data():
    assert parse_data("16/11/2026 12:04:36") == datetime(2026, 11, 16, 12, 4, 36)


def test_id_origem_hashes_the_complete_response_deterministically():
    resposta = {
        "timestamp": "16/11/2026 12:00:00",
        "placa": "ABC1D23",
        "km": "100",
    }

    assert gerar_id_origem(resposta) == gerar_id_origem(dict(reversed(list(resposta.items()))))
    assert gerar_id_origem(resposta) != gerar_id_origem({**resposta, "km": "101"})


def test_separa_modelo_e_placa_do_carro():
    assert separar_veiculo("Modelo Teste ABC-1D23") == ("Modelo Teste", "ABC1D23")
    assert separar_veiculo("Modelo Teste ABC1D23") == ("Modelo Teste", "ABC1D23")


def test_transforma_coluna_carro_sem_campos_separados():
    colunas = {
        "timestamp": "Carimbo de data/hora",
        "responsavel": "Nome do responsável",
        "setor": "Setor",
        "cidade": "Cidade",
        "km": "Quilometragem",
        "carro": "Carro",
        "modelo": "Modelo do veículo",
        "placa": "Placa",
    }
    registro = transformar_linha(
        {
            "Carimbo de data/hora": "16/11/2026 12:04:36",
            "Nome do responsável": "pessoa teste",
            "Setor": "",
            "Cidade": "cidade teste",
            "Quilometragem": "123",
            "Carro": "Modelo Teste ABC-1D23",
        },
        colunas,
    )
    assert registro.valido
    assert registro.placa == "ABC1D23"
    assert registro.modelo == "Modelo Teste"
    assert registro.responsavel == "Pessoa Teste"
