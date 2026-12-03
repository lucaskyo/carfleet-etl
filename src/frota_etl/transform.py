from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import json
import re
import unicodedata
from typing import Any


PREPOSICOES = {"de", "da", "do", "das", "dos", "e"}
MOTIVO_KM_MENOR = "km menor que o anterior (verifique também o registro anterior)"
MOTIVO_SALTO_KM = "salto suspeito de km"
MOTIVOS_REJEICAO_KM = {MOTIVO_KM_MENOR, MOTIVO_SALTO_KM}
REGEX_PLACA = re.compile(r"^[A-Z]{3}[0-9][A-Z0-9][0-9]{2}$")
REGEX_PLACA_EM_TEXTO = re.compile(
    r"[A-Z]{3}[-\s]?[0-9][A-Z0-9][-]?[0-9]{2}",
    re.IGNORECASE,
)


def normalizar_texto(valor: Any) -> str:
    """Limpa espaços para tornar comparações previsíveis."""
    return re.sub(r"\s+", " ", str(valor or "").strip())


def normalizar_nome(valor: Any) -> str:
    """Padroniza nomes sem alterar preposições comuns."""
    partes = normalizar_texto(valor).lower().split()
    return " ".join(
        parte if parte in PREPOSICOES else parte.capitalize() for parte in partes
    )


def chave_nome(valor: Any) -> str:
    """Cria a chave estável usada para localizar motoristas."""
    texto = normalizar_texto(valor).lower()
    return "".join(
        caractere
        for caractere in unicodedata.normalize("NFD", texto)
        if unicodedata.category(caractere) != "Mn"
    )


def normalizar_placa(valor: Any) -> str:
    """Remove separadores e padroniza a placa."""
    return re.sub(r"[-\s]", "", normalizar_texto(valor)).upper()


def validar_placa(valor: Any) -> bool:
    """Aceita os formatos antigo e Mercosul."""
    return bool(REGEX_PLACA.fullmatch(normalizar_placa(valor)))


def separar_veiculo(valor: Any) -> tuple[str, str]:
    """Separa modelo e placa de texto como 'Polo TLH-4H18'."""
    texto = normalizar_texto(valor)
    correspondencia = REGEX_PLACA_EM_TEXTO.search(texto)
    if not correspondencia:
        return texto, ""
    placa = normalizar_placa(correspondencia.group(0))
    modelo = re.sub(
        r"\s+",
        " ",
        texto[:correspondencia.start()] + " " + texto[correspondencia.end():],
    ).strip()
    return modelo, placa


def converter_km(valor: Any) -> int:
    """Converte quilometragem brasileira e rejeita valores inválidos."""
    texto = normalizar_texto(valor).replace(".", "")
    if not re.fullmatch(r"\d+", texto):
        raise ValueError("quilometragem inválida")
    return int(texto)


def parse_data(valor: Any) -> datetime:
    """Converte o carimbo local do Forms para um datetime."""
    return datetime.strptime(normalizar_texto(valor), "%d/%m/%Y %H:%M:%S")


def formatar_data(data: datetime) -> str:
    return data.strftime("%Y-%m-%d %H:%M:%S")


def gerar_id_origem(resposta: dict[str, str]) -> str:
    """Gera hash determinístico da resposta completa para idempotência."""
    payload = json.dumps(resposta, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def gerar_id_origem_legado(timestamp_original: Any, placa: Any) -> str:
    """Recria o identificador anterior para reconhecer registros existentes."""
    return f"{normalizar_texto(timestamp_original)}|{normalizar_placa(placa)}"


@dataclass
class RegistroTransformado:
    id_origem: str
    data_hora_original: str
    placa_original: str
    responsavel_original: str
    setor_original: str
    cidade_original: str
    km_original: str
    modelo_original: str
    data_hora: str | None = None
    placa: str = ""
    responsavel: str = ""
    setor: str = ""
    cidade: str = ""
    modelo: str = ""
    km: int | None = None
    motivo: str | None = None

    @property
    def valido(self) -> bool:
        return self.motivo is None


def transformar_linha(linha: dict[str, Any], colunas: dict[str, str]) -> RegistroTransformado:
    """Valida uma linha e conserva os valores originais para rejeições."""
    original = {
        nome: normalizar_texto(linha.get(coluna, ""))
        for nome, coluna in colunas.items()
    }
    placa_informada = original.get("placa", "")
    modelo_informado = original.get("modelo", "")
    if not placa_informada:
        carro = original.get("carro", "")
        modelo_do_carro, placa_informada = separar_veiculo(carro)
        modelo_informado = modelo_informado or modelo_do_carro

    resultado = RegistroTransformado(
        id_origem=gerar_id_origem(original),
        data_hora_original=original.get("timestamp", ""),
        placa_original=placa_informada,
        responsavel_original=original.get("responsavel", ""),
        setor_original=original.get("setor", ""),
        cidade_original=original.get("cidade", ""),
        km_original=original.get("km", ""),
        modelo_original=modelo_informado,
    )
    obrigatorios = ("timestamp", "responsavel", "cidade", "km")
    vazios = [campo for campo in obrigatorios if not original[campo]]
    if vazios:
        resultado.motivo = f"campo obrigatório vazio: {', '.join(vazios)}"
        return resultado
    resultado.placa = normalizar_placa(placa_informada)
    if not validar_placa(resultado.placa):
        resultado.motivo = "placa inválida"
        return resultado
    try:
        resultado.km = converter_km(original["km"])
    except ValueError as erro:
        resultado.motivo = str(erro)
        return resultado
    try:
        data = parse_data(original["timestamp"])
    except ValueError:
        resultado.motivo = "data inválida (use DD/MM/AAAA HH:MM:SS)"
        return resultado
    if data > datetime.now() + timedelta(days=1):
        resultado.motivo = "data mais de um dia no futuro"
        return resultado
    resultado.data_hora = formatar_data(data)
    resultado.responsavel = normalizar_nome(original["responsavel"])
    resultado.setor = normalizar_nome(original.get("setor", ""))
    resultado.cidade = normalizar_nome(original["cidade"])
    resultado.modelo = normalizar_texto(modelo_informado)
    return resultado


def validar_consistencia(
    registros: list[RegistroTransformado],
    limite_salto_km: int,
    referencias: dict[str, tuple[int, str]] | None = None,
) -> None:
    """Valida registros novos contra a última quilometragem conhecida."""
    referencias = referencias or {}
    grupos: dict[str, list[RegistroTransformado]] = {}
    for registro in registros:
        if registro.valido:
            grupos.setdefault(registro.placa, []).append(registro)
    for placa, grupo in grupos.items():
        grupo.sort(key=lambda item: (item.data_hora or "", item.id_origem))
        referencia = referencias.get(placa)
        for registro in grupo:
            if registro.km is None:
                continue
            if referencia is None:
                referencia = (registro.km, registro.data_hora or "")
                continue
            diferenca = registro.km - referencia[0]
            if diferenca < 0:
                registro.motivo = MOTIVO_KM_MENOR
            elif diferenca > limite_salto_km:
                registro.motivo = MOTIVO_SALTO_KM
            else:
                referencia = (registro.km, registro.data_hora or "")
