from __future__ import annotations

import base64
import binascii
import io
import uuid
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_PHOTO_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB
MAX_PHOTO_DIMENSION_PX = 1600
PHOTO_WEBP_QUALITY = 78

MAX_SIGNATURE_BYTES = 2 * 1024 * 1024  # 2 MB
SIGNATURE_DATA_URL_PREFIX = "data:image/png;base64,"


@dataclass(frozen=True)
class ProcessedPhoto:
    content_file: ContentFile
    width: int
    height: int
    file_size_bytes: int


def _convert_to_rgb_without_alpha(image: Image.Image) -> Image.Image:
    """Converte imagens com transparência (RGBA/LA/P) para RGB sobre fundo branco."""
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if image.mode != "RGB":
        return image.convert("RGB")
    return image


def process_uploaded_photo(uploaded_file) -> ProcessedPhoto:
    """
    Valida, corrige orientação EXIF, redimensiona (máx. 1600px no maior lado),
    converte para RGB e serializa em WebP otimizado (~78%) removendo metadados EXIF.
    """
    if uploaded_file is None:
        raise ValidationError("Selecione uma imagem para envio.")

    file_size = getattr(uploaded_file, "size", None)
    if file_size is not None and file_size > MAX_PHOTO_UPLOAD_BYTES:
        raise ValidationError("A foto excede o limite máximo permitido de 15 MB.")

    try:
        uploaded_file.seek(0)
        raw_bytes = uploaded_file.read()
    except Exception as exc:
        raise ValidationError("Não foi possível ler o arquivo de imagem enviado.") from exc

    if not raw_bytes:
        raise ValidationError("O arquivo de imagem enviado está vazio.")
    if len(raw_bytes) > MAX_PHOTO_UPLOAD_BYTES:
        raise ValidationError("A foto excede o limite máximo permitido de 15 MB.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.load()
            transposed = ImageOps.exif_transpose(img)
            rgb_img = _convert_to_rgb_without_alpha(transposed)

            if max(rgb_img.width, rgb_img.height) > MAX_PHOTO_DIMENSION_PX:
                rgb_img.thumbnail(
                    (MAX_PHOTO_DIMENSION_PX, MAX_PHOTO_DIMENSION_PX),
                    Image.Resampling.LANCZOS,
                )

            # Copia os pixels para uma imagem limpa, garantindo remoção total de EXIF/ICC pesados
            clean_img = Image.new("RGB", rgb_img.size)
            clean_img.paste(rgb_img)

            output = io.BytesIO()
            clean_img.save(output, format="WEBP", quality=PHOTO_WEBP_QUALITY, method=6)
            webp_bytes = output.getvalue()
            width, height = clean_img.size
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError("Arquivo inválido. Envie uma imagem JPEG, PNG ou WebP válida.") from exc

    filename = f"{uuid.uuid4()}.webp"
    return ProcessedPhoto(
        content_file=ContentFile(webp_bytes, name=filename),
        width=width,
        height=height,
        file_size_bytes=len(webp_bytes),
    )


def decode_signature_data_url(data_url: str) -> ContentFile:
    """
    Valida um data URL PNG gerado pelo canvas HTML5, verifica que não está vazio
    e re-serializa como PNG limpo e otimizado.
    """
    raw = (data_url or "").strip()
    if not raw.startswith(SIGNATURE_DATA_URL_PREFIX):
        raise ValidationError("Desenhe a assinatura no campo indicado antes de salvar.")

    b64_payload = raw[len(SIGNATURE_DATA_URL_PREFIX) :]
    if not b64_payload:
        raise ValidationError("Assinatura vazia. Desenhe no quadro antes de salvar.")

    try:
        decoded_bytes = base64.b64decode(b64_payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValidationError("Formato de assinatura inválido.") from exc

    if not decoded_bytes or len(decoded_bytes) > MAX_SIGNATURE_BYTES:
        raise ValidationError("A assinatura enviada é inválida ou excede o limite de 2 MB.")

    try:
        with Image.open(io.BytesIO(decoded_bytes)) as img:
            img.load()
            if img.format != "PNG":
                raise ValidationError("A assinatura deve estar no formato PNG.")

            rgba = img.convert("RGBA")
            alpha_bbox = rgba.getchannel("A").getbbox()
            if alpha_bbox is None:
                raise ValidationError("A assinatura está em branco. Assine no quadro antes de salvar.")

            # Garante que há pixels efetivamente desenhados (não apenas fundo branco opaco)
            rgb_check = _convert_to_rgb_without_alpha(rgba)
            non_white_bbox = ImageOps.invert(rgb_check).getbbox()
            if non_white_bbox is None:
                raise ValidationError("A assinatura está em branco. Assine no quadro antes de salvar.")

            output = io.BytesIO()
            rgba.save(output, format="PNG", optimize=True)
            png_bytes = output.getvalue()
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError("Não foi possível processar a imagem da assinatura.") from exc

    return ContentFile(png_bytes, name=f"{uuid.uuid4()}.png")
