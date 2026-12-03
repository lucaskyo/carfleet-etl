from datetime import datetime

from openpyxl import Workbook, load_workbook

from frota_etl.main import exportar
from frota_etl.transform import RegistroTransformado


def test_export_appends_once_with_existing_date_format_and_ignores_description(tmp_path):
    arquivo = tmp_path / "controle.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Data", "Placa", "Modelo", "Responsável", "Setor", "KM Atual", "Cidades", "Descrição"])
    sheet.append([datetime(2026, 11, 18), "ABC1D23", "Modelo Teste", "Pessoa Exemplo", "Setor Teste", 100, "Cidade Teste", "manter"])
    sheet["A2"].number_format = "dd/mm/yyyy"
    workbook.save(arquivo)
    registro = RegistroTransformado(
        id_origem="19/11/2026 10:00:00|DEF2G34",
        data_hora_original="19/11/2026 10:00:00",
        placa_original="DEF2G34",
        responsavel_original="Pessoa Teste",
        setor_original="Setor Teste",
        cidade_original="Cidade Teste",
        km_original="123",
        modelo_original="Modelo Teste",
        data_hora="2026-11-19 10:00:00",
        placa="DEF2G34",
        responsavel="Pessoa Teste",
        setor="Setor Teste",
        cidade="Cidade Teste",
        modelo="Modelo Teste",
        km=123,
    )

    exportar(str(arquivo), [registro])
    exportar(str(arquivo), [registro])

    atualizado = load_workbook(arquivo, data_only=True).active
    assert atualizado["A3"].value == datetime(2026, 11, 19, 10, 0)
    assert atualizado["A3"].number_format == "dd/mm/yyyy"
    assert [atualizado.cell(3, coluna).value for coluna in range(2, 8)] == [
        "DEF2G34", "Modelo Teste", "Pessoa Teste", "Setor Teste", 123, "Cidade Teste"
    ]
    assert atualizado["H3"].value is None
    assert atualizado["A4"].value is None


def test_export_uses_date_format_when_existing_dates_are_text(tmp_path):
    arquivo = tmp_path / "controle.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Data", "Placa", "Modelo", "Responsável", "Setor", "KM Atual", "Cidades"])
    sheet.append(["07/10/2026", "ABC1D23", "Modelo Teste", "Pessoa Exemplo", "Setor Teste", 100, "Cidade Teste"])
    workbook.save(arquivo)
    registro = RegistroTransformado(
        id_origem="08/10/2026 10:00:00|DEF2G34",
        data_hora_original="08/10/2026 10:00:00",
        placa_original="DEF2G34",
        responsavel_original="Pessoa Teste",
        setor_original="Setor Teste",
        cidade_original="Cidade Teste",
        km_original="123",
        modelo_original="Modelo Teste",
        data_hora="2026-10-08 10:00:00",
        placa="DEF2G34",
        responsavel="Pessoa Teste",
        setor="Setor Teste",
        cidade="Cidade Teste",
        modelo="Modelo Teste",
        km=123,
    )

    exportar(str(arquivo), [registro])

    atualizado = load_workbook(arquivo, data_only=True).active
    assert atualizado["A3"].value == datetime(2026, 10, 8, 10, 0)
    assert atualizado["A3"].number_format == "dd/mm/yyyy"


def test_export_deduplicates_existing_text_date(tmp_path):
    arquivo = tmp_path / "controle.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Data", "Placa", "Modelo", "Responsável", "Setor", "KM", "Cidade"])
    sheet.append(["01/12/2026", "ABC1D23", "Modelo Teste", "Pessoa Teste", "Setor Teste", 123, "Cidade Teste"])
    workbook.save(arquivo)
    registro = RegistroTransformado(
        id_origem="new-id",
        data_hora_original="01/12/2026 10:00:00",
        placa_original="ABC1D23",
        responsavel_original="Pessoa Teste",
        setor_original="Setor Teste",
        cidade_original="Cidade Teste",
        km_original="123",
        modelo_original="Modelo Teste",
        data_hora="2026-12-01 10:00:00",
        placa="ABC1D23",
        responsavel="Pessoa Teste",
        setor="Setor Teste",
        cidade="Cidade Teste",
        modelo="Modelo Teste",
        km=123,
    )

    exportar(str(arquivo), [registro])

    assert load_workbook(arquivo, data_only=True).active.max_row == 2

