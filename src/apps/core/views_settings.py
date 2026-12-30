from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.verticals.registry import vertical_registry

from .decorators import role_required, tenant_login_required
from .forms import OrganizationSettingsForm
from .models import Membership, Organization
from .services.branding import remove_organization_logo, update_organization_logo

MANAGEMENT_ROLES = (Membership.Role.ADMIN, Membership.Role.MANAGER)

LOGO_CONTENT_TYPE_BY_EXT = {
    "png": "image/png",
    "webp": "image/webp",
}


def _strict_logo_content_type(file_name: str) -> str:
    if "." in file_name:
        ext = file_name.rsplit(".", 1)[-1].lower()
        if ext in LOGO_CONTENT_TYPE_BY_EXT:
            return LOGO_CONTENT_TYPE_BY_EXT[ext]
    return "image/png"


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def organization_settings(request: HttpRequest) -> HttpResponse:
    org = request.organization
    is_admin = request.membership.role == Membership.Role.ADMIN

    if request.method == "POST":
        if not is_admin:
            raise PermissionDenied(
                "Apenas administradores podem alterar as configurações da organização."
            )

        form = OrganizationSettingsForm(
            request.POST,
            request.FILES,
            organization=org,
            read_only=False,
        )
        if form.is_valid():
            logo_file = form.cleaned_data.get("logo_file")
            try:
                with transaction.atomic():
                    org.name = form.cleaned_data["name"].strip()
                    org.document = (form.cleaned_data.get("document") or "").strip()
                    org.timezone = form.cleaned_data["timezone"]
                    org.settings = form.build_settings_payload()
                    org.save(update_fields=["name", "document", "timezone", "settings", "updated_at"])
                    if logo_file is not None:
                        update_organization_logo(org, logo_file)
            except ValidationError as exc:
                for msg in exc.messages:
                    form.add_error("logo_file", msg)
            else:
                messages.success(request, "Configurações da organização salvas com sucesso.")
                return redirect("core:organization_settings")
    else:
        form = OrganizationSettingsForm(organization=org, read_only=not is_admin)

    enabled_keys = set(vertical_registry.get_enabled_keys(org))
    logo_version = int(org.updated_at.timestamp()) if org.updated_at else 0

    return render(
        request,
        "core/settings/organization.html",
        {
            "form": form,
            "organization": org,
            "is_admin": is_admin,
            "available_verticals": vertical_registry.all(),
            "enabled_vertical_keys": enabled_keys,
            "logo_version": logo_version,
        },
    )


@require_POST
@role_required(Membership.Role.ADMIN)
def organization_logo_remove(request: HttpRequest) -> HttpResponse:
    removed = remove_organization_logo(request.organization)
    if removed:
        messages.success(request, "Logo da organização removida com sucesso.")
    else:
        messages.info(request, "A organização não possui logo cadastrada.")
    return redirect("core:organization_settings")


@require_GET
@tenant_login_required
def serve_organization_logo(request: HttpRequest, org_pk) -> HttpResponse:
    org = get_object_or_404(
        Organization.objects.filter(pk=request.organization.pk),
        pk=org_pk,
    )
    if not org.has_logo:
        raise Http404("Logo da organização não encontrada.")

    try:
        file_handle = org.logo.open("rb")
    except FileNotFoundError as exc:
        raise Http404("Arquivo da logo não encontrado.") from exc

    response = FileResponse(
        file_handle,
        content_type=_strict_logo_content_type(org.logo.name),
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response
