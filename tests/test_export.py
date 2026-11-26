from datetime import datetime

from openpyxl import Workbook, load_workbook

from frota_etl.main import exportar
from frota_etl.transform import RegistroTransformado


def test_export_appends_once_with_existing_date_format_and_ignores_description(tmp_path):
    arquivo = tmp_path / "controle.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Data", "Placa", "Modelo", "Responsável", "Setor", "KM Atual", "Cidades", "Descrição"])
    sheet.append([datetime(2026, 11, 18), "ABC1234", "Uno", "Ana", "Operações", 100, "Sorocaba", "manter"])
    sheet["A2"].number_format = "dd/mm/yyyy"
    workbook.save(arquivo)
    registro = RegistroTransformado(
        id_origem="19/11/2026 10:00:00|TLH4H18",
        data_hora_original="19/11/2026 10:00:00",
        placa_original="TLH4H18",
        responsavel_original="Paulo",
        setor_original="Engenharia",
        cidade_original="Itapetininga",
        km_original="123",
        modelo_original="Polo",
        data_hora="2026-11-19 10:00:00",
        placa="TLH4H18",
        responsavel="Paulo",
        setor="Engenharia",
        cidade="Itapetininga",
        modelo="Polo",
        km=123,
    )

    exportar(str(arquivo), [registro])
    exportar(str(arquivo), [registro])

    atualizado = load_workbook(arquivo, data_only=True).active
    assert atualizado["A3"].value == datetime(2026, 11, 19, 10, 0)
    assert atualizado["A3"].number_format == "dd/mm/yyyy"
    assert [atualizado.cell(3, coluna).value for coluna in range(2, 8)] == [
        "TLH4H18", "Polo", "Paulo", "Engenharia", 123, "Itapetininga"
    ]
    assert atualizado["H3"].value is None
    assert atualizado["A4"].value is None

