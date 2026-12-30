from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core.decorators import role_required, tenant_login_required
from apps.core.models import Asset, Membership

from .forms import QuickQRWorkOrderForm, WorkOrderCreateForm
from .models import WorkOrder, WorkOrderItem, WorkOrderPhoto
from .services.compliance import get_asset_compliance_summary
from .services.work_orders import (
    WorkOrderCompletionError,
    WorkOrderLockedError,
    add_work_order_photo,
    cancel_work_order,
    complete_work_order,
    create_work_order,
    delete_work_order_photo,
    get_completion_blockers,
    save_work_order_execution,
    save_work_order_signature,
    start_work_order,
)

MANAGEMENT_ROLES = (Membership.Role.ADMIN, Membership.Role.MANAGER)


def _extract_validation_messages(exc: ValidationError) -> list[str]:
    if hasattr(exc, "messages") and exc.messages:
        return list(exc.messages)
    return [str(exc)]


def _get_active_asset_or_404(organization, pk) -> Asset:
    return get_object_or_404(
        Asset.objects.for_organization(organization)
        .select_related("site", "site__client", "organization")
        .filter(
            is_active=True,
            site__is_active=True,
            site__client__is_active=True,
            organization__is_active=True,
        ),
        pk=pk,
    )


def _build_work_order_detail_context(
    work_order: WorkOrder,
    *,
    error_messages: list[str] | None = None,
) -> dict:
    items = list(
        work_order.items.prefetch_related("photos").order_by("order", "created_at")
    )
    all_photos = list(
        work_order.photos.select_related("work_order_item").order_by("created_at")
    )
    general_photos = [photo for photo in all_photos if photo.work_order_item_id is None]
    all_photos_count = len(all_photos)
    blockers = [] if work_order.is_locked else get_completion_blockers(work_order)

    maps_url = ""
    if work_order.has_geolocation:
        maps_url = f"https://www.google.com/maps?q={work_order.latitude:.6f},{work_order.longitude:.6f}"

    return {
        "wo": work_order,
        "items": items,
        "all_photos": all_photos,
        "general_photos": general_photos,
        "all_photos_count": all_photos_count,
        "completion_blockers": blockers,
        "error_messages": error_messages or [],
        "maps_url": maps_url,
    }


# ==============================================================================
# Atendimento Rápido Pós-QR Code (?asset_token=...)
# ==============================================================================


@require_GET
@tenant_login_required
def asset_quick_service(request: HttpRequest, pk) -> HttpResponse:
    org = request.organization
    asset = _get_active_asset_or_404(org, pk)

    active_work_orders = list(
        WorkOrder.objects.for_organization(org)
        .select_related("assigned_to", "recurrence_plan", "checklist_template")
        .filter(asset=asset, status__in=WorkOrder.ACTIVE_STATUSES)
        .order_by("scheduled_for", "-created_at")
    )
    recent_completed = list(
        WorkOrder.objects.for_organization(org)
        .select_related("completed_by")
        .filter(asset=asset, status=WorkOrder.Status.COMPLETED)
        .order_by("-completed_at")[:3]
    )
    form = QuickQRWorkOrderForm(organization=org, asset=asset)
    compliance = get_asset_compliance_summary(asset)

    return render(
        request,
        "operations/work_orders/quick_service.html",
        {
            "asset": asset,
            "compliance": compliance,
            "active_work_orders": active_work_orders,
            "recent_completed": recent_completed,
            "form": form,
        },
    )


@require_POST
@tenant_login_required
def asset_start_qr_work_order(request: HttpRequest, pk) -> HttpResponse:
    org = request.organization
    asset = _get_active_asset_or_404(org, pk)
    form = QuickQRWorkOrderForm(request.POST, organization=org, asset=asset)

    if not form.is_valid():
        for field_errors in form.errors.values():
            for err in field_errors:
                messages.error(request, err)
        return redirect("operations:asset_quick_service", pk=asset.pk)

    work_order = create_work_order(
        organization=org,
        asset=asset,
        origin=WorkOrder.Origin.SCANNED_QR,
        checklist_template=form.cleaned_data.get("checklist_template"),
        recurrence_plan=form.cleaned_data.get("recurrence_plan"),
        assigned_to=request.user,
        title=form.cleaned_data.get("title") or "",
        auto_start=True,
    )
    messages.success(request, "Ordem de serviço aberta e iniciada via QR Code.")
    return redirect("operations:work_order_detail", pk=work_order.pk)


# ==============================================================================
# Listagem e Abertura Manual (Backoffice)
# ==============================================================================


@require_GET
@tenant_login_required
def work_order_list(request: HttpRequest) -> HttpResponse:
    org = request.organization
    status_filter = (request.GET.get("status") or "").strip()
    origin_filter = (request.GET.get("origin") or "").strip()
    asset_filter = (request.GET.get("asset") or "").strip()
    only_mine = request.GET.get("mine") == "1"

    work_orders = (
        WorkOrder.objects.for_organization(org)
        .select_related(
            "asset",
            "asset__site",
            "asset__site__client",
            "assigned_to",
            "completed_by",
            "recurrence_plan",
        )
        .order_by("-created_at")
    )
    if status_filter == "active":
        work_orders = work_orders.filter(status__in=WorkOrder.ACTIVE_STATUSES)
    elif status_filter:
        work_orders = work_orders.filter(status=status_filter)
    if origin_filter:
        work_orders = work_orders.filter(origin=origin_filter)
    if asset_filter:
        work_orders = work_orders.filter(asset_id=asset_filter)
    if only_mine:
        work_orders = work_orders.filter(assigned_to=request.user)

    assets = (
        Asset.objects.for_organization(org)
        .select_related("site", "site__client")
        .filter(is_active=True)
        .order_by("site__client__name", "site__name", "name")
    )

    return render(
        request,
        "operations/work_orders/list.html",
        {
            "work_orders": work_orders[:100],
            "assets": assets,
            "selected_status": status_filter,
            "selected_origin": origin_filter,
            "selected_asset": asset_filter,
            "only_mine": only_mine,
            "status_choices": WorkOrder.Status.choices,
            "origin_choices": WorkOrder.Origin.choices,
        },
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def work_order_create(request: HttpRequest) -> HttpResponse:
    org = request.organization
    initial = {}
    if request.GET.get("asset"):
        initial["asset"] = request.GET["asset"]

    form = WorkOrderCreateForm(request.POST or None, organization=org, initial=initial)
    if request.method == "POST" and form.is_valid():
        wo = create_work_order(
            organization=org,
            asset=form.cleaned_data["asset"],
            origin=WorkOrder.Origin.MANUAL_BACKOFFICE,
            checklist_template=form.cleaned_data.get("checklist_template"),
            recurrence_plan=form.cleaned_data.get("recurrence_plan"),
            assigned_to=form.cleaned_data.get("assigned_to"),
            title=form.cleaned_data.get("title") or "",
            scheduled_for=form.cleaned_data.get("scheduled_for"),
            notes=form.cleaned_data.get("notes") or "",
        )
        messages.success(request, f"Ordem de serviço '{wo.title}' criada com sucesso.")
        return redirect("operations:work_order_detail", pk=wo.pk)

    return render(
        request,
        "operations/work_orders/create.html",
        {"form": form, "page_title": "Nova Ordem de Serviço"},
    )


# ==============================================================================
# Detalhe e Execução em Campo Mobile-First
# ==============================================================================


@require_GET
@tenant_login_required
def work_order_detail(request: HttpRequest, pk) -> HttpResponse:
    wo = get_object_or_404(
        WorkOrder.objects.for_organization(request.organization).select_related(
            "asset",
            "asset__site",
            "asset__site__client",
            "checklist_template",
            "recurrence_plan",
            "assigned_to",
            "completed_by",
        ),
        pk=pk,
    )
    return render(
        request,
        "operations/work_orders/detail.html",
        _build_work_order_detail_context(wo),
    )


@require_POST
@tenant_login_required
def work_order_start(request: HttpRequest, pk) -> HttpResponse:
    wo = get_object_or_404(WorkOrder.objects.for_organization(request.organization), pk=pk)
    try:
        start_work_order(wo, request.user)
    except WorkOrderLockedError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=409,
        )
    messages.success(request, "Execução da ordem de serviço iniciada.")
    return redirect("operations:work_order_detail", pk=wo.pk)


@require_POST
@tenant_login_required
def work_order_save(request: HttpRequest, pk) -> HttpResponse:
    wo = get_object_or_404(
        WorkOrder.objects.for_organization(request.organization).select_related(
            "asset",
            "asset__site",
            "asset__site__client",
            "checklist_template",
            "recurrence_plan",
            "assigned_to",
            "completed_by",
        ),
        pk=pk,
    )

    item_payloads: dict[str, dict] = {}
    for item in wo.items.all():
        item_key = str(item.pk)
        item_payloads[item_key] = {
            "value": request.POST.get(f"item_{item_key}_value", ""),
            "observation": request.POST.get(f"item_{item_key}_obs", ""),
        }

    notes = request.POST.get("notes")
    latitude = request.POST.get("latitude")
    longitude = request.POST.get("longitude")
    geo_accuracy_m = request.POST.get("geo_accuracy_m")

    try:
        save_work_order_execution(
            work_order=wo,
            user=request.user,
            item_payloads=item_payloads,
            notes=notes,
            latitude=latitude,
            longitude=longitude,
            geo_accuracy_m=geo_accuracy_m,
        )
    except WorkOrderLockedError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=409,
        )
    except ValidationError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=400,
        )

    messages.success(request, "Progresso da ordem de serviço salvo com sucesso.")
    return redirect("operations:work_order_detail", pk=wo.pk)


@require_POST
@tenant_login_required
def work_order_photo_upload(request: HttpRequest, pk) -> HttpResponse:
    wo = get_object_or_404(
        WorkOrder.objects.for_organization(request.organization).select_related(
            "asset",
            "asset__site",
            "asset__site__client",
            "checklist_template",
            "recurrence_plan",
            "assigned_to",
            "completed_by",
        ),
        pk=pk,
    )

    uploaded_file = request.FILES.get("image")
    caption = request.POST.get("caption", "")
    item_id = (request.POST.get("work_order_item_id") or "").strip()
    target_item = None
    if item_id:
        target_item = get_object_or_404(WorkOrderItem, pk=item_id, work_order=wo)

    try:
        add_work_order_photo(
            work_order=wo,
            uploaded_file=uploaded_file,
            uploaded_by=request.user,
            work_order_item=target_item,
            caption=caption,
        )
    except WorkOrderLockedError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=409,
        )
    except ValidationError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=400,
        )

    messages.success(request, "Foto de evidência otimizada e anexada com sucesso.")
    return redirect("operations:work_order_detail", pk=wo.pk)


@require_POST
@tenant_login_required
def work_order_photo_delete(request: HttpRequest, pk, photo_pk) -> HttpResponse:
    wo = get_object_or_404(
        WorkOrder.objects.for_organization(request.organization).select_related(
            "asset",
            "asset__site",
            "asset__site__client",
            "checklist_template",
            "recurrence_plan",
            "assigned_to",
            "completed_by",
        ),
        pk=pk,
    )
    photo = get_object_or_404(
        WorkOrderPhoto.objects.for_organization(request.organization),
        pk=photo_pk,
        work_order=wo,
    )
    try:
        delete_work_order_photo(photo)
    except WorkOrderLockedError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=409,
        )

    messages.success(request, "Foto removida.")
    return redirect("operations:work_order_detail", pk=wo.pk)


@require_POST
@tenant_login_required
def work_order_signature_save(request: HttpRequest, pk) -> HttpResponse:
    wo = get_object_or_404(
        WorkOrder.objects.for_organization(request.organization).select_related(
            "asset",
            "asset__site",
            "asset__site__client",
            "checklist_template",
            "recurrence_plan",
            "assigned_to",
            "completed_by",
        ),
        pk=pk,
    )

    signer_name = request.POST.get("signer_name", "")
    signer_document = request.POST.get("signer_document", "")
    signature_data = request.POST.get("signature_data", "")

    try:
        save_work_order_signature(
            work_order=wo,
            user=request.user,
            signer_name=signer_name,
            signer_document=signer_document,
            signature_data_url=signature_data,
        )
    except WorkOrderLockedError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=409,
        )
    except ValidationError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=400,
        )

    messages.success(request, "Assinatura do responsável local salva com sucesso.")
    return redirect("operations:work_order_detail", pk=wo.pk)


@require_POST
@tenant_login_required
def work_order_complete(request: HttpRequest, pk) -> HttpResponse:
    wo = get_object_or_404(
        WorkOrder.objects.for_organization(request.organization).select_related(
            "asset",
            "asset__site",
            "asset__site__client",
            "checklist_template",
            "recurrence_plan",
            "assigned_to",
            "completed_by",
        ),
        pk=pk,
    )
    try:
        complete_work_order(wo, request.user)
    except WorkOrderLockedError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=409,
        )
    except WorkOrderCompletionError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=400,
        )

    messages.success(
        request,
        "Ordem de serviço concluída e travada para auditoria com sucesso.",
    )
    return redirect("operations:work_order_detail", pk=wo.pk)


@require_POST
@role_required(*MANAGEMENT_ROLES)
def work_order_cancel(request: HttpRequest, pk) -> HttpResponse:
    wo = get_object_or_404(
        WorkOrder.objects.for_organization(request.organization).select_related(
            "asset",
            "asset__site",
            "asset__site__client",
            "checklist_template",
            "recurrence_plan",
            "assigned_to",
            "completed_by",
        ),
        pk=pk,
    )
    try:
        cancel_work_order(wo)
    except WorkOrderLockedError as exc:
        wo.refresh_from_db()
        return render(
            request,
            "operations/work_orders/detail.html",
            _build_work_order_detail_context(wo, error_messages=_extract_validation_messages(exc)),
            status=409,
        )

    messages.success(request, "Ordem de serviço cancelada.")
    return redirect("operations:work_order_detail", pk=wo.pk)
