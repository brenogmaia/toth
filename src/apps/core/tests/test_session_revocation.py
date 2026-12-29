import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.core.models import User


@pytest.mark.django_db
def test_management_email_password_login_sets_organization_in_session(admin_a, org_a):
    admin_user, _ = admin_a
    http_client = DjangoTestClient()

    resp = http_client.post(
        reverse("core:login"),
        {"email": admin_user.email.upper(), "password": "Password123!"},
    )
    assert resp.status_code == 302
    assert resp["Location"] == reverse("core:dashboard")
    assert http_client.session["organization_id"] == str(org_a.pk)

    dash = http_client.get(reverse("core:dashboard"))
    assert dash.status_code == 200


@pytest.mark.django_db
def test_instant_revocation_when_membership_is_deactivated(auth_client_factory, tech_a, org_a):
    tech_user, tech_membership, _ = tech_a
    http_tech = auth_client_factory(tech_user, org_a)

    # Sessão ativa acessa normalmente
    assert http_tech.get(reverse("core:dashboard")).status_code == 200

    # Gestão desativa a membership no banco
    tech_membership.is_active = False
    tech_membership.save(update_fields=["is_active", "updated_at"])

    # Próxima requisição é bloqueada imediatamente e a sessão encerrada no servidor
    revoked_resp = http_tech.get(reverse("core:dashboard"))
    assert revoked_resp.status_code == 302
    assert reverse("core:login") in revoked_resp["Location"]
    assert "_auth_user_id" not in http_tech.session


@pytest.mark.django_db
def test_instant_revocation_when_user_or_organization_is_deactivated(
    auth_client_factory, manager_a, org_a
):
    manager_user, _ = manager_a
    http_mgr = auth_client_factory(manager_user, org_a)
    assert http_mgr.get(reverse("core:dashboard")).status_code == 200

    org_a.is_active = False
    org_a.save(update_fields=["is_active", "updated_at"])

    revoked_resp = http_mgr.get(reverse("core:dashboard"))
    assert revoked_resp.status_code == 302
    assert reverse("core:login") in revoked_resp["Location"]
    assert "_auth_user_id" not in http_mgr.session


@pytest.mark.django_db
def test_superuser_can_access_django_admin_without_membership_in_session():
    su = User.objects.create_superuser(
        email="root@garciamaia.com.br",
        full_name="Root Admin",
        password="RootPassword123!",
    )
    http_client = DjangoTestClient()
    http_client.force_login(su)

    resp = http_client.get("/admin/")
    assert resp.status_code == 200
    assert "_auth_user_id" in http_client.session
