"""Configuração carregada do ambiente."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

COLUNAS = {
    "timestamp": "Carimbo de data/hora",
    "responsavel": "Responsável",
    "cidade": "Cidade",
    "km": "Quilometragem",
    "carro": "Carro",
    "setor": "Setor",
    "modelo": "Modelo do veículo",
    "placa": "Placa",
}


def _bool_env(nome: str, padrao: bool) -> bool:
    valor = os.getenv(nome)
    if valor is None:
        return padrao
    return valor.strip().lower() in {"1", "true", "sim", "yes"}


@dataclass(frozen=True)
class Config:
    google_credenciais: str
    google_sheet_id: str
    google_aba: str
    db_path: Path
    limite_salto_km: int
    auto_cadastrar_veiculo: bool
    excel_relacao: str
    excel_destino: str
    margem_linhas: int


def ler_config() -> Config:
    limite_salto_km = int(os.getenv("LIMITE_SALTO_KM", "3000"))
    if limite_salto_km < 0:
        raise ValueError("LIMITE_SALTO_KM deve ser maior ou igual a zero")
    return Config(
        google_credenciais=os.getenv("GOOGLE_CREDENCIAIS", ""),
        google_sheet_id=os.getenv("GOOGLE_SHEET_ID", ""),
        google_aba=os.getenv("GOOGLE_ABA", ""),
        db_path=Path(os.getenv("DB_PATH", "")),
        limite_salto_km=limite_salto_km,
        auto_cadastrar_veiculo=_bool_env("AUTO_CADASTRAR_VEICULO", True),
        excel_relacao=os.getenv("EXCEL_RELACAO", ""),
        excel_destino=os.getenv("EXCEL_DESTINO", ""),
        margem_linhas=int(os.getenv("MARGEM_LINHAS", "50")),
    )
