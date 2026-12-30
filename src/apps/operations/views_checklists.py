from __future__ import annotations

import json

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core.decorators import role_required
from apps.core.models import Membership
from apps.verticals.registry import vertical_registry

from .forms import ChecklistItemFormSet, ChecklistTemplateForm
from .models import ChecklistTemplate

MANAGEMENT_ROLES = (Membership.Role.ADMIN, Membership.Role.MANAGER)


@require_GET
@role_required(*MANAGEMENT_ROLES)
def checklist_list(request: HttpRequest) -> HttpResponse:
    templates = (
        ChecklistTemplate.objects.for_organization(request.organization)
        .prefetch_related("items")
        .order_by("-is_active", "name")
    )
    vertical_checklist_packs = vertical_registry.get_active_checklist_pack_plugins(
        request.organization
    )
    return render(
        request,
        "operations/checklists/list.html",
        {
            "templates": templates,
            "vertical_checklist_packs": vertical_checklist_packs,
        },
    )


@require_POST
@role_required(*MANAGEMENT_ROLES)
def checklist_install_pack(request: HttpRequest, vertical_key: str) -> HttpResponse:
    org = request.organization
    if not vertical_registry.is_enabled(org, vertical_key):
        raise Http404("Pacote de checklist não disponível para esta organização.")
    plugin = vertical_registry.get(vertical_key)
    if plugin is None or not plugin.has_checklist_pack:
        raise Http404("Pacote de checklist não encontrado.")

    result = plugin.install_checklist_pack(org)
    if result.created > 0:
        messages.success(
            request,
            f"Pacote '{plugin.name}' instalado: {result.created} template(s) criado(s), "
            f"{result.existing} já existente(s).",
        )
    else:
        messages.info(
            request,
            f"Todos os {result.existing} template(s) do pacote '{plugin.name}' já estão instalados.",
        )
    return redirect("operations:checklist_list")


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def checklist_create(request: HttpRequest) -> HttpResponse:
    form = ChecklistTemplateForm(request.POST or None)
    formset = ChecklistItemFormSet(request.POST or None, prefix="items")

    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            template = form.save(commit=False)
            template.organization = request.organization
            template.save()
            formset.instance = template
            formset.save()
        messages.success(request, f"Template '{template.name}' criado com sucesso.")
        return redirect("operations:checklist_detail", pk=template.pk)

    return render(
        request,
        "operations/checklists/form.html",
        {
            "form": form,
            "formset": formset,
            "page_title": "Novo Template de Checklist",
        },
    )


@require_GET
@role_required(*MANAGEMENT_ROLES)
def checklist_detail(request: HttpRequest, pk) -> HttpResponse:
    template = get_object_or_404(
        ChecklistTemplate.objects.for_organization(request.organization).prefetch_related("items"),
        pk=pk,
    )
    return render(
        request,
        "operations/checklists/detail.html",
        {
            "template_obj": template,
            "items": template.items.order_by("order", "created_at"),
            "has_historical_usage": template.has_historical_usage,
            "metadata_pretty": json.dumps(template.metadata or {}, ensure_ascii=False, indent=2),
        },
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def checklist_edit(request: HttpRequest, pk) -> HttpResponse:
    template = get_object_or_404(
        ChecklistTemplate.objects.for_organization(request.organization),
        pk=pk,
    )
    form = ChecklistTemplateForm(request.POST or None, instance=template)
    formset = ChecklistItemFormSet(request.POST or None, instance=template, prefix="items")

    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            form.save()
            formset.save()
        messages.success(
            request,
            f"Template '{template.name}' atualizado. Ordens de serviço já geradas permanecem intactas.",
        )
        return redirect("operations:checklist_detail", pk=template.pk)

    return render(
        request,
        "operations/checklists/form.html",
        {
            "form": form,
            "formset": formset,
            "template_obj": template,
            "page_title": f"Editar Template: {template.name}",
        },
    )


@require_POST
@role_required(*MANAGEMENT_ROLES)
def checklist_toggle_active(request: HttpRequest, pk) -> HttpResponse:
    template = get_object_or_404(
        ChecklistTemplate.objects.for_organization(request.organization),
        pk=pk,
    )
    template.is_active = not template.is_active
    template.save(update_fields=["is_active", "updated_at"])
    if template.is_active:
        messages.success(request, f"Template '{template.name}' reativado.")
    else:
        messages.success(
            request,
            f"Template '{template.name}' desativado logicamente (histórico preservado).",
        )
    return redirect("operations:checklist_detail", pk=template.pk)
