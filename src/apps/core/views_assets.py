from __future__ import annotations

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.operations.models import RecurrencePlan, WorkOrder
from apps.operations.services.compliance import get_asset_compliance_summary
from apps.verticals.registry import vertical_registry

from .decorators import role_required, tenant_login_required
from .forms import AssetForm, ClientForm, SiteForm
from .models import Asset, Client, Membership, Site
from .services.qrcode import generate_asset_qr_svg

MANAGEMENT_ROLES = (Membership.Role.ADMIN, Membership.Role.MANAGER)


# ==============================================================================
# Clientes
# ==============================================================================


@require_GET
@tenant_login_required
def client_list(request: HttpRequest) -> HttpResponse:
    clients = Client.objects.for_organization(request.organization).order_by("-is_active", "name")
    return render(request, "core/clients/list.html", {"clients": clients})


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def client_create(request: HttpRequest) -> HttpResponse:
    form = ClientForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        client = form.save(commit=False)
        client.organization = request.organization
        client.is_active = True
        client.save()
        messages.success(request, f"Cliente {client.name} cadastrado com sucesso.")
        return redirect("core:client_detail", pk=client.pk)
    return render(
        request,
        "core/clients/form.html",
        {"form": form, "page_title": "Novo Cliente"},
    )


@require_GET
@tenant_login_required
def client_detail(request: HttpRequest, pk) -> HttpResponse:
    client = get_object_or_404(Client.objects.for_organization(request.organization), pk=pk)
    sites = client.sites.order_by("-is_active", "name")
    return render(
        request,
        "core/clients/detail.html",
        {
            "client_obj": client,
            "sites": sites,
        },
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def client_edit(request: HttpRequest, pk) -> HttpResponse:
    client = get_object_or_404(Client.objects.for_organization(request.organization), pk=pk)
    form = ClientForm(request.POST or None, instance=client)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Cliente {client.name} atualizado com sucesso.")
        return redirect("core:client_detail", pk=client.pk)
    return render(
        request,
        "core/clients/form.html",
        {"form": form, "client_obj": client, "page_title": f"Editar Cliente: {client.name}"},
    )


@require_POST
@role_required(*MANAGEMENT_ROLES)
def client_delete(request: HttpRequest, pk) -> HttpResponse:
    client = get_object_or_404(Client.objects.for_organization(request.organization), pk=pk)
    if client.sites.filter(is_active=True).exists():
        messages.error(
            request,
            "Não é possível desativar este cliente enquanto houver unidades ativas vinculadas.",
        )
        return redirect("core:client_detail", pk=client.pk)

    client.is_active = False
    client.save(update_fields=["is_active", "updated_at"])
    messages.success(request, f"Cliente {client.name} desativado com sucesso.")
    return redirect("core:client_list")


@require_POST
@role_required(*MANAGEMENT_ROLES)
def client_reactivate(request: HttpRequest, pk) -> HttpResponse:
    client = get_object_or_404(Client.objects.for_organization(request.organization), pk=pk)
    if not client.is_active:
        client.is_active = True
        client.save(update_fields=["is_active", "updated_at"])
        messages.success(request, f"Cliente {client.name} reativado com sucesso.")
    return redirect("core:client_detail", pk=client.pk)


# ==============================================================================
# Unidades (Sites)
# ==============================================================================


@require_GET
@tenant_login_required
def site_list(request: HttpRequest) -> HttpResponse:
    org = request.organization
    client_filter = (request.GET.get("client") or "").strip()
    sites = (
        Site.objects.for_organization(org)
        .select_related("client")
        .order_by("-is_active", "client__name", "name")
    )
    if client_filter:
        sites = sites.filter(client_id=client_filter)
    clients = Client.objects.for_organization(org).order_by("name")
    return render(
        request,
        "core/sites/list.html",
        {"sites": sites, "clients": clients, "selected_client": client_filter},
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def site_create(request: HttpRequest) -> HttpResponse:
    initial = {}
    if request.GET.get("client"):
        initial["client"] = request.GET["client"]
    form = SiteForm(request.POST or None, organization=request.organization, initial=initial)
    if request.method == "POST" and form.is_valid():
        site = form.save(commit=False)
        site.organization = request.organization
        site.is_active = True
        site.save()
        messages.success(request, f"Unidade {site.name} cadastrada com sucesso.")
        return redirect("core:site_detail", pk=site.pk)
    return render(
        request,
        "core/sites/form.html",
        {"form": form, "page_title": "Nova Unidade"},
    )


@require_GET
@tenant_login_required
def site_detail(request: HttpRequest, pk) -> HttpResponse:
    org = request.organization
    site = get_object_or_404(
        Site.objects.for_organization(org).select_related("client"),
        pk=pk,
    )
    # Carrega todos os ativos da unidade sem truncamento para cálculo fiel pelos painéis de verticais
    assets = list(site.assets.order_by("-is_active", "name"))
    vertical_panels = vertical_registry.get_site_detail_panels(org, site, assets)
    return render(
        request,
        "core/sites/detail.html",
        {
            "site": site,
            "assets": assets,
            "vertical_panels": vertical_panels,
        },
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def site_edit(request: HttpRequest, pk) -> HttpResponse:
    site = get_object_or_404(Site.objects.for_organization(request.organization), pk=pk)
    form = SiteForm(request.POST or None, instance=site, organization=request.organization)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Unidade {site.name} atualizada com sucesso.")
        return redirect("core:site_detail", pk=site.pk)
    return render(
        request,
        "core/sites/form.html",
        {"form": form, "site": site, "page_title": f"Editar Unidade: {site.name}"},
    )


@require_POST
@role_required(*MANAGEMENT_ROLES)
def site_delete(request: HttpRequest, pk) -> HttpResponse:
    site = get_object_or_404(Site.objects.for_organization(request.organization), pk=pk)
    if site.assets.filter(is_active=True).exists():
        messages.error(
            request,
            "Não é possível desativar esta unidade enquanto houver ativos ativos vinculados.",
        )
        return redirect("core:site_detail", pk=site.pk)

    site.is_active = False
    site.save(update_fields=["is_active", "updated_at"])
    messages.success(request, f"Unidade {site.name} desativada com sucesso.")
    return redirect("core:site_list")


@require_POST
@role_required(*MANAGEMENT_ROLES)
def site_reactivate(request: HttpRequest, pk) -> HttpResponse:
    site = get_object_or_404(
        Site.objects.for_organization(request.organization).select_related("client"),
        pk=pk,
    )
    if not site.client.is_active:
        messages.error(
            request,
            "Não é possível reativar esta unidade enquanto o cliente vinculado estiver inativo.",
        )
        return redirect("core:site_detail", pk=site.pk)

    if not site.is_active:
        site.is_active = True
        site.save(update_fields=["is_active", "updated_at"])
        messages.success(request, f"Unidade {site.name} reativada com sucesso.")
    return redirect("core:site_detail", pk=site.pk)


# ==============================================================================
# Ativos (Assets) e Etiqueta QR Code SVG
# ==============================================================================


@require_GET
@tenant_login_required
def asset_list(request: HttpRequest) -> HttpResponse:
    org = request.organization
    site_filter = (request.GET.get("site") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()

    assets = (
        Asset.objects.for_organization(org)
        .select_related("site", "site__client")
        .order_by("-is_active", "site__client__name", "site__name", "name")
    )
    if site_filter:
        assets = assets.filter(site_id=site_filter)
    if status_filter:
        assets = assets.filter(status=status_filter)

    sites = Site.objects.for_organization(org).select_related("client").order_by("client__name", "name")
    return render(
        request,
        "core/assets/list.html",
        {
            "assets": assets,
            "sites": sites,
            "selected_site": site_filter,
            "selected_status": status_filter,
            "status_choices": Asset.Status.choices,
        },
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def asset_create(request: HttpRequest) -> HttpResponse:
    org = request.organization
    initial = {}
    if request.GET.get("site"):
        initial["site"] = request.GET["site"]

    data = request.POST or None
    form = AssetForm(data, organization=org, initial=initial)
    vertical_sections = vertical_registry.build_asset_form_sections(org, data=data, instance=None)

    if request.method == "POST":
        form_valid = form.is_valid()
        verticals_valid = all(section.form.is_valid() for section in vertical_sections)
        if form_valid and verticals_valid:
            asset = form.save(commit=False)
            asset.organization = org
            asset.is_active = True
            asset.metadata = vertical_registry.apply_asset_form_sections_to_metadata(
                asset.metadata,
                vertical_sections,
            )
            asset.save()
            messages.success(request, f"Ativo {asset.name} cadastrado com sucesso.")
            return redirect("core:asset_detail", pk=asset.pk)

    return render(
        request,
        "core/assets/form.html",
        {
            "form": form,
            "vertical_sections": vertical_sections,
            "page_title": "Novo Ativo",
        },
    )


@require_GET
@tenant_login_required
def asset_detail(request: HttpRequest, pk) -> HttpResponse:
    org = request.organization
    asset = get_object_or_404(
        Asset.objects.for_organization(org).select_related("site", "site__client", "organization"),
        pk=pk,
    )
    compliance = get_asset_compliance_summary(asset)
    vertical_panels = vertical_registry.get_asset_detail_panels(org, asset)
    recurrence_plans = list(
        RecurrencePlan.objects.for_organization(org)
        .select_related("checklist_template")
        .filter(asset=asset)
        .order_by("-is_active", "next_due_date", "name")
    )
    for plan in recurrence_plans:
        plan.organization = org
        plan.computed_status = plan.get_status()
        plan.computed_status_label = plan.get_status_label()

    recent_work_orders = list(
        WorkOrder.objects.for_organization(org)
        .select_related("assigned_to", "completed_by")
        .filter(asset=asset)
        .order_by("-created_at")[:6]
    )

    return render(
        request,
        "core/assets/detail.html",
        {
            "asset": asset,
            "compliance": compliance,
            "vertical_panels": vertical_panels,
            "recurrence_plans": recurrence_plans,
            "recent_work_orders": recent_work_orders,
        },
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def asset_edit(request: HttpRequest, pk) -> HttpResponse:
    org = request.organization
    asset = get_object_or_404(Asset.objects.for_organization(org), pk=pk)
    data = request.POST or None
    form = AssetForm(data, instance=asset, organization=org)
    vertical_sections = vertical_registry.build_asset_form_sections(org, data=data, instance=asset)

    if request.method == "POST":
        form_valid = form.is_valid()
        verticals_valid = all(section.form.is_valid() for section in vertical_sections)
        if form_valid and verticals_valid:
            updated_asset = form.save(commit=False)
            updated_asset.metadata = vertical_registry.apply_asset_form_sections_to_metadata(
                asset.metadata,
                vertical_sections,
            )
            updated_asset.save()
            messages.success(request, f"Ativo {updated_asset.name} atualizado com sucesso.")
            return redirect("core:asset_detail", pk=updated_asset.pk)

    return render(
        request,
        "core/assets/form.html",
        {
            "form": form,
            "vertical_sections": vertical_sections,
            "asset": asset,
            "page_title": f"Editar Ativo: {asset.name}",
        },
    )


@require_POST
@role_required(*MANAGEMENT_ROLES)
def asset_delete(request: HttpRequest, pk) -> HttpResponse:
    asset = get_object_or_404(Asset.objects.for_organization(request.organization), pk=pk)
    asset.is_active = False
    asset.status = Asset.Status.INACTIVE
    asset.save(update_fields=["is_active", "status", "updated_at"])
    messages.success(request, f"Ativo {asset.name} desativado com sucesso.")
    return redirect("core:asset_list")


@require_POST
@role_required(*MANAGEMENT_ROLES)
def asset_reactivate(request: HttpRequest, pk) -> HttpResponse:
    asset = get_object_or_404(
        Asset.objects.for_organization(request.organization).select_related("site", "site__client"),
        pk=pk,
    )
    if not asset.site.client.is_active or not asset.site.is_active:
        messages.error(
            request,
            "Não é possível reativar este ativo enquanto a unidade ou o cliente vinculados estiverem inativos.",
        )
        return redirect("core:asset_detail", pk=asset.pk)

    if not asset.is_active:
        asset.is_active = True
        update_fields = ["is_active", "updated_at"]
        if asset.status == Asset.Status.INACTIVE:
            asset.status = Asset.Status.ACTIVE
            update_fields.append("status")
        asset.save(update_fields=update_fields)
        messages.success(request, f"Ativo {asset.name} reativado com sucesso.")
    return redirect("core:asset_detail", pk=asset.pk)


@require_GET
@tenant_login_required
def asset_qr_svg(request: HttpRequest, pk) -> HttpResponse:
    asset = get_object_or_404(Asset.objects.for_organization(request.organization), pk=pk)
    svg_bytes = generate_asset_qr_svg(asset)
    response = HttpResponse(svg_bytes, content_type="image/svg+xml")
    if request.GET.get("download") == "1":
        base_name = slugify(asset.code or asset.name) or str(asset.pk)
        response["Content-Disposition"] = f'attachment; filename="qr-{base_name}.svg"'
    return response
