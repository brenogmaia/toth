from io import BytesIO

import segno

from apps.core.models import Asset


def generate_asset_qr_svg(asset: Asset, *, scale: int = 6, border: int = 2) -> bytes:
    """Gera etiqueta QR Code em formato SVG apontando para a URL pública do ativo."""
    qr = segno.make(asset.public_url, error="m")
    buffer = BytesIO()
    qr.save(buffer, kind="svg", xmldecl=True, scale=scale, border=border, dark="#0f172a")
    return buffer.getvalue()
