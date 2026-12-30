from __future__ import annotations

import io
import uuid
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from PIL import Image, ImageOps, UnidentifiedImageError

from apps.core.models import Organization

MAX_LOGO_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_LOGO_WIDTH_PX = 800
MAX_LOGO_HEIGHT_PX = 320
LOGO_WEBP_QUALITY = 88


@dataclass(frozen=True)
class ProcessedLogo:
    content_file: ContentFile
    width: int
    height: int
    file_size_bytes: int
    has_alpha: bool


def _image_has_transparency(image: Image.Image) -> bool:
    if image.mode in ("RGBA", "LA", "PA"):
        return True
    if image.mode == "P" and "transparency" in image.info:
        return True
    return False


def process_organization_logo(uploaded_file) -> ProcessedLogo:
    """
    Valida e otimiza a logo da organização via Pillow:
    - Corrige orientação EXIF e redimensiona proporcionalmente (máx. 800x320px).
    - Preserva transparência (PNG otimizado em RGBA, inclusive para imagens em modo P com transparência).
    - Imagens opacas são salvas em WebP otimizado.
    - Reconstrói imagem limpa sem metadados EXIF/ICC pesados.
    """
    if uploaded_file is None:
        raise ValidationError("Selecione um arquivo de imagem para a logo.")

    file_size = getattr(uploaded_file, "size", None)
    if file_size is not None and file_size > MAX_LOGO_UPLOAD_BYTES:
        raise ValidationError("A logo excede o limite máximo permitido de 5 MB.")

    try:
        uploaded_file.seek(0)
        raw_bytes = uploaded_file.read()
    except Exception as exc:
        raise ValidationError("Não foi possível ler o arquivo de imagem enviado.") from exc

    if not raw_bytes:
        raise ValidationError("O arquivo de logo enviado está vazio.")
    if len(raw_bytes) > MAX_LOGO_UPLOAD_BYTES:
        raise ValidationError("A logo excede o limite máximo permitido de 5 MB.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.load()
            transposed = ImageOps.exif_transpose(img)
            has_alpha = _image_has_transparency(transposed)

            if has_alpha:
                working = transposed.convert("RGBA")
                working.thumbnail((MAX_LOGO_WIDTH_PX, MAX_LOGO_HEIGHT_PX), Image.Resampling.LANCZOS)
                clean_img = Image.new("RGBA", working.size)
                clean_img.paste(working)

                output = io.BytesIO()
                clean_img.save(output, format="PNG", optimize=True)
                logo_bytes = output.getvalue()
                ext = "png"
            else:
                working = transposed.convert("RGB")
                working.thumbnail((MAX_LOGO_WIDTH_PX, MAX_LOGO_HEIGHT_PX), Image.Resampling.LANCZOS)
                clean_img = Image.new("RGB", working.size)
                clean_img.paste(working)

                output = io.BytesIO()
                clean_img.save(output, format="WEBP", quality=LOGO_WEBP_QUALITY, method=6)
                logo_bytes = output.getvalue()
                ext = "webp"

            width, height = clean_img.size
    except (
        Image.DecompressionBombError,
        UnidentifiedImageError,
        OSError,
        ValueError,
    ) as exc:
        raise ValidationError(
            "Arquivo inválido. Envie uma imagem PNG, WebP ou JPEG válida."
        ) from exc

    filename = f"logo_{uuid.uuid4()}.{ext}"
    return ProcessedLogo(
        content_file=ContentFile(logo_bytes, name=filename),
        width=width,
        height=height,
        file_size_bytes=len(logo_bytes),
        has_alpha=has_alpha,
    )


@transaction.atomic
def update_organization_logo(organization: Organization, uploaded_file) -> Organization:
    processed = process_organization_logo(uploaded_file)
    old_name = organization.logo.name if organization.has_logo else ""

    organization.logo.save(processed.content_file.name, processed.content_file, save=False)
    organization.save(update_fields=["logo", "updated_at"])

    new_name = organization.logo.name if organization.has_logo else ""
    if old_name and old_name != new_name:
        transaction.on_commit(lambda old=old_name: default_storage.delete(old))

    return organization


@transaction.atomic
def remove_organization_logo(organization: Organization) -> bool:
    if not organization.has_logo:
        return False

    old_name = organization.logo.name
    organization.logo = None
    organization.save(update_fields=["logo", "updated_at"])

    if old_name:
        transaction.on_commit(lambda old=old_name: default_storage.delete(old))

    return True
