import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.core.models import Membership, User, UserPhone


@pytest.mark.django_db
def test_multiple_technicians_without_email_coexist(org_a):
    t1 = User.objects.create_user(full_name="Técnico Um", email=None)
    t2 = User.objects.create_user(full_name="Técnico Dois", email="")

    m1 = Membership.objects.create(user=t1, organization=org_a, role=Membership.Role.TECHNICIAN)
    m2 = Membership.objects.create(user=t2, organization=org_a, role=Membership.Role.TECHNICIAN)

    assert t1.email is None
    assert t2.email is None
    assert t1.username != t2.username
    assert m1.role == Membership.Role.TECHNICIAN
    assert m2.role == Membership.Role.TECHNICIAN


@pytest.mark.django_db
def test_admin_and_manager_require_email(org_a):
    user_no_email = User.objects.create_user(full_name="Sem Email", email=None)

    with pytest.raises(ValidationError):
        Membership.objects.create(user=user_no_email, organization=org_a, role=Membership.Role.ADMIN)

    with pytest.raises(ValidationError):
        Membership.objects.create(user=user_no_email, organization=org_a, role=Membership.Role.MANAGER)


@pytest.mark.django_db
def test_email_is_case_insensitive_unique():
    User.objects.create_user(full_name="Usuário Um", email="Gestor@Empresa.com")
    with pytest.raises(IntegrityError):
        User.objects.create_user(full_name="Usuário Dois", email="gestor@empresa.com")


@pytest.mark.django_db
def test_multiple_user_phones_global_uniqueness_and_individual_toggle(
    auth_client_factory, admin_a, tech_a, org_a, org_b
):
    admin_user, _ = admin_a
    tech_user, tech_membership, primary_phone = tech_a

    # Segundo telefone para o mesmo técnico com normalização de máscara
    secondary_phone = UserPhone.objects.create(
        user=tech_user,
        phone_e164="+55 (11) 98888-2222",
        label="Reserva",
        is_primary=False,
        is_active=True,
    )
    assert secondary_phone.phone_e164 == "+5511988882222"

    # Unicidade global (outro usuário em outra organização não pode reutilizar o mesmo E.164)
    other_user = User.objects.create_user(full_name="Outro Técnico", email=None)
    Membership.objects.create(user=other_user, organization=org_b, role=Membership.Role.TECHNICIAN)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            UserPhone.objects.create(
                user=other_user,
                phone_e164="+5511999991111",
                label="Duplicado",
            )

    # Troca atômica de telefone principal via view
    http_client = auth_client_factory(admin_user, org_a)
    resp_primary = http_client.post(
        reverse("core:team_phone_set_primary", args=[tech_membership.pk, secondary_phone.pk])
    )
    assert resp_primary.status_code == 302
    primary_phone.refresh_from_db()
    secondary_phone.refresh_from_db()
    assert primary_phone.is_primary is False
    assert secondary_phone.is_primary is True

    # Desativação individual do primeiro telefone mantém o segundo ativo
    resp_toggle = http_client.post(
        reverse("core:team_phone_toggle", args=[tech_membership.pk, primary_phone.pk])
    )
    assert resp_toggle.status_code == 302
    primary_phone.refresh_from_db()
    secondary_phone.refresh_from_db()
    assert primary_phone.is_active is False
    assert secondary_phone.is_active is True


@pytest.mark.django_db
def test_technician_cannot_manage_team_or_phones(auth_client_factory, tech_a, org_a):
    tech_user, tech_membership, phone = tech_a
    http_client = auth_client_factory(tech_user, org_a)

    assert http_client.get(reverse("core:team_list")).status_code == 403
    assert http_client.post(
        reverse("core:team_phone_add", args=[tech_membership.pk]),
        {"phone_e164": "+5511977776666", "label": "Extra"},
    ).status_code == 403
    assert http_client.post(
        reverse("core:team_phone_toggle", args=[tech_membership.pk, phone.pk])
    ).status_code == 403


@pytest.mark.django_db
def test_team_hierarchy_and_self_deactivation_guards(
    auth_client_factory, admin_a, manager_a, tech_a, org_a
):
    admin_user, admin_membership = admin_a
    manager_user, manager_membership = manager_a
    _, tech_membership, _ = tech_a

    manager_client = auth_client_factory(manager_user, org_a)

    # Manager não pode criar usuário admin
    resp_create_admin = manager_client.post(
        reverse("core:team_create"),
        {
            "full_name": "Tentativa Admin",
            "role": Membership.Role.ADMIN,
            "email": "novo.admin@example.com",
            "password": "Password123!",
            "metadata": "{}",
        },
    )
    assert resp_create_admin.status_code == 200
    assert not User.objects.filter(email="novo.admin@example.com").exists()

    # Manager não pode editar, desativar ou resetar PIN de admin
    assert manager_client.get(reverse("core:team_edit", args=[admin_membership.pk])).status_code == 403
    assert (
        manager_client.post(reverse("core:team_toggle_active", args=[admin_membership.pk])).status_code
        == 403
    )
    assert (
        manager_client.post(reverse("core:team_reset_pin", args=[admin_membership.pk])).status_code
        == 403
    )
    admin_membership.refresh_from_db()
    assert admin_membership.is_active is True

    # Manager pode gerenciar técnico normalmente
    assert (
        manager_client.post(reverse("core:team_toggle_active", args=[tech_membership.pk])).status_code
        == 302
    )
    tech_membership.refresh_from_db()
    assert tech_membership.is_active is False

    # Nenhum usuário (nem admin) pode desativar a própria Membership
    admin_client = auth_client_factory(admin_user, org_a)
    resp_self = admin_client.post(reverse("core:team_toggle_active", args=[admin_membership.pk]))
    assert resp_self.status_code == 302
    admin_membership.refresh_from_db()
    assert admin_membership.is_active is True
