from __future__ import annotations

from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET

from apps.core.decorators import tenant_login_required

from .models import WorkOrder, WorkOrderPhoto

CONTENT_TYPE_BY_EXT = {
    "webp": "image/webp",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
}


def _strict_image_content_type(file_name: str, default: str = "image/webp") -> str:
    if "." in file_name:
        ext = file_name.rsplit(".", 1)[-1].lower()
        if ext in CONTENT_TYPE_BY_EXT:
            return CONTENT_TYPE_BY_EXT[ext]
    return default


@require_GET
@tenant_login_required
def serve_work_order_photo(request: HttpRequest, pk) -> HttpResponse:
    photo = get_object_or_404(
        WorkOrderPhoto.objects.for_organization(request.organization),
        pk=pk,
    )
    if not photo.image or not photo.image.name:
        raise Http404("Imagem não encontrada.")

    try:
        file_handle = photo.image.open("rb")
    except FileNotFoundError as exc:
        raise Http404("Arquivo de imagem não encontrado.") from exc

    response = FileResponse(
        file_handle,
        content_type=_strict_image_content_type(photo.image.name, default="image/webp"),
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, max-age=300"
    return response


@require_GET
@tenant_login_required
def serve_work_order_signature(request: HttpRequest, pk) -> HttpResponse:
    wo = get_object_or_404(
        WorkOrder.objects.for_organization(request.organization),
        pk=pk,
    )
    if not wo.has_signature:
        raise Http404("Assinatura não encontrada.")

    try:
        file_handle = wo.signature_image.open("rb")
    except FileNotFoundError as exc:
        raise Http404("Arquivo de assinatura não encontrado.") from exc

    response = FileResponse(file_handle, content_type="image/png")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, max-age=300"
    return response
