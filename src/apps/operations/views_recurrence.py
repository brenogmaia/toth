from __future__ import annotations

from datetime import timedelta

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core.decorators import role_required, tenant_login_required
from apps.core.models import Asset, Membership

from .forms import RecurrencePlanForm
from .models import ChecklistTemplate, RecurrencePlan, WorkOrder
from .services.recurrence import generate_due_work_orders
from .services.timezones import get_organization_localdate

MANAGEMENT_ROLES = (Membership.Role.ADMIN, Membership.Role.MANAGER)
INTERVAL_PRESETS = (30, 60, 90, 180, 365)


def _build_template_suggestions(templates_qs) -> dict[str, dict[str, int]]:
    suggestions: dict[str, dict[str, int]] = {}
    for tpl in templates_qs:
        meta = tpl.metadata if isinstance(tpl.metadata, dict) else {}
        interval = meta.get("suggested_interval_days")
        lead_time = meta.get("suggested_lead_time_days")
        entry: dict[str, int] = {}
        if isinstance(interval, int) and not isinstance(interval, bool) and interval >= 1:
            entry["interval_days"] = interval
        if isinstance(lead_time, int) and not isinstance(lead_time, bool) and lead_time >= 0:
            entry["lead_time_days"] = lead_time
        if entry:
            suggestions[str(tpl.pk)] = entry
    return suggestions


@require_GET
@tenant_login_required
def recurrence_list(request: HttpRequest) -> HttpResponse:
    org = request.organization
    status_filter = (request.GET.get("status") or "").strip()
    asset_filter = (request.GET.get("asset") or "").strip()
    show_inactive = request.GET.get("inactive") == "1"

    plans_qs = (
        RecurrencePlan.objects.for_organization(org)
        .select_related("asset", "asset__site", "asset__site__client", "checklist_template")
        .order_by("-is_active", "next_due_date", "name")
    )
    if not show_inactive:
        plans_qs = plans_qs.filter(is_active=True)
    if asset_filter:
        plans_qs = plans_qs.filter(asset_id=asset_filter)

    org_today = get_organization_localdate(org)
    active_wo_by_plan = dict(
        WorkOrder.objects.for_organization(org)
        .filter(recurrence_plan__isnull=False, status__in=WorkOrder.ACTIVE_STATUSES)
        .values_list("recurrence_plan_id", "pk")
    )

    plan_rows = []
    for plan in plans_qs:
        plan.organization = org
        computed_status = plan.get_status(reference_date=org_today)
        if status_filter and computed_status != status_filter:
            continue
        plan_rows.append(
            {
                "plan": plan,
                "status": computed_status,
                "status_label": RecurrencePlan.ComplianceStatus(computed_status).label,
                "active_work_order_id": active_wo_by_plan.get(plan.pk),
            }
        )

    assets = (
        Asset.objects.for_organization(org)
        .select_related("site", "site__client")
        .filter(is_active=True)
        .order_by("site__client__name", "site__name", "name")
    )

    return render(
        request,
        "operations/recurrence/list.html",
        {
            "plan_rows": plan_rows,
            "assets": assets,
            "selected_status": status_filter,
            "selected_asset": asset_filter,
            "show_inactive": show_inactive,
            "status_choices": RecurrencePlan.ComplianceStatus.choices,
            "org_today": org_today,
        },
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def recurrence_create(request: HttpRequest) -> HttpResponse:
    org = request.organization
    org_today = get_organization_localdate(org)
    initial = {
        "interval_days": 30,
        "lead_time_days": 7,
        "next_due_date": org_today + timedelta(days=30),
        "is_active": True,
    }
    if request.GET.get("asset"):
        initial["asset"] = request.GET["asset"]

    template_param = (request.GET.get("template") or "").strip()
    if template_param:
        preselected = ChecklistTemplate.objects.for_organization(org).filter(
            pk=template_param,
            is_active=True,
        ).first()
        if preselected is not None:
            initial["checklist_template"] = str(preselected.pk)
            meta = preselected.metadata if isinstance(preselected.metadata, dict) else {}
            suggested_interval = meta.get("suggested_interval_days")
            suggested_lead = meta.get("suggested_lead_time_days")
            if isinstance(suggested_interval, int) and not isinstance(suggested_interval, bool) and suggested_interval >= 1:
                initial["interval_days"] = suggested_interval
                initial["next_due_date"] = org_today + timedelta(days=suggested_interval)
            if isinstance(suggested_lead, int) and not isinstance(suggested_lead, bool) and suggested_lead >= 0:
                initial["lead_time_days"] = suggested_lead

    form = RecurrencePlanForm(request.POST or None, organization=org, initial=initial)
    if request.method == "POST" and form.is_valid():
        plan = form.save(commit=False)
        plan.organization = org
        plan.save()
        messages.success(request, f"Plano de recorrência '{plan.name}' criado com sucesso.")
        return redirect("operations:recurrence_list")

    template_suggestions = _build_template_suggestions(form.fields["checklist_template"].queryset)

    return render(
        request,
        "operations/recurrence/form.html",
        {
            "form": form,
            "page_title": "Novo Plano de Recorrência",
            "interval_presets": INTERVAL_PRESETS,
            "template_suggestions": template_suggestions,
            "is_create": True,
        },
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def recurrence_edit(request: HttpRequest, pk) -> HttpResponse:
    org = request.organization
    plan = get_object_or_404(RecurrencePlan.objects.for_organization(org), pk=pk)
    form = RecurrencePlanForm(request.POST or None, instance=plan, organization=org)

    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Plano de recorrência '{plan.name}' atualizado.")
        return redirect("operations:recurrence_list")

    return render(
        request,
        "operations/recurrence/form.html",
        {
            "form": form,
            "plan": plan,
            "page_title": f"Editar Plano: {plan.name}",
            "interval_presets": INTERVAL_PRESETS,
            "template_suggestions": {},
            "is_create": False,
        },
    )


@require_POST
@role_required(*MANAGEMENT_ROLES)
def recurrence_toggle_active(request: HttpRequest, pk) -> HttpResponse:
    plan = get_object_or_404(RecurrencePlan.objects.for_organization(request.organization), pk=pk)
    plan.is_active = not plan.is_active
    plan.save(update_fields=["is_active", "updated_at"])
    if plan.is_active:
        messages.success(request, f"Plano '{plan.name}' reativado.")
    else:
        messages.success(request, f"Plano '{plan.name}' desativado.")
    return redirect("operations:recurrence_list")


@require_POST
@role_required(*MANAGEMENT_ROLES)
def recurrence_run_now(request: HttpRequest) -> HttpResponse:
    result = generate_due_work_orders(organization=request.organization)
    messages.success(
        request,
        f"Verificação concluída: {result.created} OS gerada(s), "
        f"{result.skipped_existing} plano(s) já com OS ativa ({result.checked} verificado(s)).",
    )
    return redirect("operations:recurrence_list")
