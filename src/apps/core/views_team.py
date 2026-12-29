from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .decorators import role_required
from .forms import MemberCreateForm, MemberEditForm, UserPhoneForm
from .models import Membership, UserPhone
from .services.access_links import generate_access_link

MANAGEMENT_ROLES = (Membership.Role.ADMIN, Membership.Role.MANAGER)


def _ensure_hierarchy_permission(actor_membership: Membership, target_membership: Membership) -> None:
    """Impede que um gestor (`manager`) altere, desative ou gerencie um administrador (`admin`)."""
    if (
        actor_membership.role == Membership.Role.MANAGER
        and target_membership.role == Membership.Role.ADMIN
    ):
        raise PermissionDenied("Gestores não têm permissão para gerenciar administradores.")


def _get_org_membership(request: HttpRequest, pk) -> Membership:
    return get_object_or_404(
        Membership.objects.for_organization(request.organization)
        .select_related("user", "organization")
        .prefetch_related("user__phones"),
        pk=pk,
    )


@require_GET
@role_required(*MANAGEMENT_ROLES)
def team_list(request: HttpRequest) -> HttpResponse:
    memberships = (
        Membership.objects.for_organization(request.organization)
        .select_related("user")
        .prefetch_related("user__phones")
        .order_by("-is_active", "user__full_name")
    )
    return render(
        request,
        "core/team/list.html",
        {
            "memberships": memberships,
        },
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def team_create(request: HttpRequest) -> HttpResponse:
    form = MemberCreateForm(
        request.POST or None,
        organization=request.organization,
        actor_role=request.membership.role,
    )
    if request.method == "POST" and form.is_valid():
        membership = form.save()
        messages.success(request, f"Membro {membership.user.full_name} cadastrado com sucesso.")
        return redirect("core:team_detail", pk=membership.pk)

    return render(
        request,
        "core/team/form.html",
        {
            "form": form,
            "page_title": "Novo Membro da Equipe",
            "is_edit": False,
        },
    )


@require_GET
@role_required(*MANAGEMENT_ROLES)
def team_detail(request: HttpRequest, pk) -> HttpResponse:
    membership = _get_org_membership(request, pk)
    can_manage = not (
        request.membership.role == Membership.Role.MANAGER
        and membership.role == Membership.Role.ADMIN
    )
    phones = list(membership.user.phones.all())
    active_phones = [phone for phone in phones if phone.is_active]
    return render(
        request,
        "core/team/detail.html",
        {
            "member": membership,
            "can_manage": can_manage,
            "is_self": membership.user_id == request.user.pk,
            "phones": phones,
            "active_phones": active_phones,
            "phone_form": UserPhoneForm(user=membership.user),
        },
    )


@require_http_methods(["GET", "POST"])
@role_required(*MANAGEMENT_ROLES)
def team_edit(request: HttpRequest, pk) -> HttpResponse:
    membership = _get_org_membership(request, pk)
    _ensure_hierarchy_permission(request.membership, membership)

    form = MemberEditForm(
        request.POST or None,
        membership=membership,
        actor_membership=request.membership,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Dados do membro atualizados com sucesso.")
        return redirect("core:team_detail", pk=membership.pk)

    return render(
        request,
        "core/team/form.html",
        {
            "form": form,
            "member": membership,
            "page_title": f"Editar {membership.user.full_name}",
            "is_edit": True,
        },
    )


@require_POST
@role_required(*MANAGEMENT_ROLES)
def team_toggle_active(request: HttpRequest, pk) -> HttpResponse:
    membership = _get_org_membership(request, pk)
    _ensure_hierarchy_permission(request.membership, membership)

    if membership.user_id == request.user.pk:
        if request.headers.get("HX-Request") == "true":
            return HttpResponse(
                "Você não pode desativar o seu próprio vínculo.",
                status=400,
                content_type="text/plain; charset=utf-8",
            )
        messages.error(request, "Você não pode desativar o seu próprio vínculo.")
        return redirect("core:team_detail", pk=membership.pk)

    membership.is_active = not membership.is_active
    membership.save(update_fields=["is_active", "updated_at"])

    if request.headers.get("HX-Request") == "true":
        return render(
            request,
            "core/team/partials/member_row.html",
            {"item": membership},
        )

    status_label = "ativado" if membership.is_active else "desativado"
    messages.success(request, f"Acesso de {membership.user.full_name} {status_label}.")
    return redirect("core:team_detail", pk=membership.pk)


@require_POST
@role_required(*MANAGEMENT_ROLES)
def team_reset_pin(request: HttpRequest, pk) -> HttpResponse:
    membership = _get_org_membership(request, pk)
    _ensure_hierarchy_permission(request.membership, membership)

    user = membership.user
    user.clear_pin()
    user.save(
        update_fields=[
            "pin_hash",
            "pin_failed_attempts",
            "pin_locked_until",
            "updated_at",
        ]
    )
    messages.success(
        request,
        f"PIN de {user.full_name} redefinido. O usuário poderá definir um novo PIN no próximo acesso.",
    )
    return redirect("core:team_detail", pk=membership.pk)


@require_POST
@role_required(*MANAGEMENT_ROLES)
def team_phone_add(request: HttpRequest, pk) -> HttpResponse:
    membership = _get_org_membership(request, pk)
    _ensure_hierarchy_permission(request.membership, membership)

    form = UserPhoneForm(request.POST, user=membership.user)
    if form.is_valid():
        phone = form.save()
        messages.success(request, f"Telefone {phone.phone_e164} adicionado com sucesso.")
        if request.headers.get("HX-Request") == "true":
            phones = list(membership.user.phones.all())
            return render(
                request,
                "core/team/partials/phone_list.html",
                {"member": membership, "phones": phones, "can_manage": True},
            )
    else:
        for field_errors in form.errors.values():
            for err in field_errors:
                messages.error(request, err)
        if request.headers.get("HX-Request") == "true":
            phones = list(membership.user.phones.all())
            return render(
                request,
                "core/team/partials/phone_list.html",
                {
                    "member": membership,
                    "phones": phones,
                    "can_manage": True,
                    "phone_error": "; ".join(
                        err for errs in form.errors.values() for err in errs
                    ),
                },
                status=400,
            )
    return redirect("core:team_detail", pk=membership.pk)


@require_POST
@role_required(*MANAGEMENT_ROLES)
def team_phone_toggle(request: HttpRequest, pk, phone_pk) -> HttpResponse:
    membership = _get_org_membership(request, pk)
    _ensure_hierarchy_permission(request.membership, membership)

    phone = get_object_or_404(UserPhone, pk=phone_pk, user=membership.user)
    phone.is_active = not phone.is_active
    phone.save(update_fields=["is_active", "updated_at"])

    if request.headers.get("HX-Request") == "true":
        phones = list(membership.user.phones.all())
        return render(
            request,
            "core/team/partials/phone_list.html",
            {"member": membership, "phones": phones, "can_manage": True},
        )
    return redirect("core:team_detail", pk=membership.pk)


@require_POST
@role_required(*MANAGEMENT_ROLES)
def team_phone_set_primary(request: HttpRequest, pk, phone_pk) -> HttpResponse:
    membership = _get_org_membership(request, pk)
    _ensure_hierarchy_permission(request.membership, membership)

    phone = get_object_or_404(UserPhone, pk=phone_pk, user=membership.user)
    UserPhone.set_primary(phone)

    if request.headers.get("HX-Request") == "true":
        phones = list(membership.user.phones.all())
        return render(
            request,
            "core/team/partials/phone_list.html",
            {"member": membership, "phones": phones, "can_manage": True},
        )
    return redirect("core:team_detail", pk=membership.pk)


@require_POST
@role_required(*MANAGEMENT_ROLES)
def team_generate_access_link(request: HttpRequest, pk) -> HttpResponse:
    membership = _get_org_membership(request, pk)
    _ensure_hierarchy_permission(request.membership, membership)

    phone_id = request.POST.get("phone_id")
    phone = get_object_or_404(UserPhone, pk=phone_id, user=membership.user)

    try:
        generated = generate_access_link(
            membership=membership,
            phone=phone,
            created_by=request.user,
        )
    except ValidationError as exc:
        error_msg = exc.messages[0]
        if request.headers.get("HX-Request") == "true":
            return render(
                request,
                "core/team/partials/access_link_box.html",
                {"error_message": error_msg},
                status=400,
            )
        messages.error(request, error_msg)
        return redirect("core:team_detail", pk=membership.pk)

    if request.headers.get("HX-Request") == "true":
        return render(
            request,
            "core/team/partials/access_link_box.html",
            {
                "generated": generated,
                "phone": phone,
                "member": membership,
            },
        )

    phones = list(membership.user.phones.all())
    return render(
        request,
        "core/team/detail.html",
        {
            "member": membership,
            "can_manage": True,
            "is_self": membership.user_id == request.user.pk,
            "phones": phones,
            "active_phones": [p for p in phones if p.is_active],
            "phone_form": UserPhoneForm(user=membership.user),
            "generated": generated,
            "generated_phone": phone,
        },
    )
