import re

from django.core.exceptions import ValidationError

E164_REGEX = re.compile(r"^\+[1-9]\d{7,14}$")
PIN_REGEX = re.compile(r"^\d{4,6}$")


def normalize_phone_e164(value: str) -> str:
    if value is None:
        raise ValidationError("Informe um número de telefone válido.")
    cleaned = re.sub(r"[\s().-]+", "", str(value).strip())
    if not E164_REGEX.match(cleaned):
        raise ValidationError(
            "Informe o telefone em formato internacional E.164 (ex.: +5511999999999)."
        )
    return cleaned


def validate_pin(value: str) -> str:
    cleaned = str(value or "").strip()
    if not PIN_REGEX.match(cleaned):
        raise ValidationError("O PIN deve conter de 4 a 6 dígitos numéricos.")
    return cleaned


def validate_metadata_dict(value) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        raise ValidationError("O campo metadata deve ser um objeto JSON (chave/valor).")
