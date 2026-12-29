import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.core import views
from apps.core.models import Asset, Client, Membership, Organization, Site, User


@pytest.mark.django_db
def test_dashboard_redirects_anonymous_to_login(client):
    response = client.get(reverse("core:dashboard"))

    assert response.status_code == 302
    assert reverse("core:login") in response["Location"]


@pytest.mark.django_db
def test_dashboard_returns_200_for_authenticated_member(auth_client_factory, admin_a, org_a):
    user, _ = admin_a
    http_client = auth_client_factory(user, org_a)

    response = http_client.get(reverse("core:dashboard"))

    assert response.status_code == 200
    assert org_a.name in response.content.decode("utf-8")


@pytest.mark.django_db
def test_health_returns_200_with_db_and_redis_ok(client):
    response = client.get(reverse("core:health"))

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "db": "ok",
        "redis": "ok",
    }


@pytest.mark.django_db
def test_health_returns_503_when_db_fails(client, monkeypatch):
    monkeypatch.setattr(views, "_check_database", lambda: False)

    response = client.get(reverse("core:health"))

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "db": "error",
        "redis": "ok",
    }


@pytest.mark.django_db
def test_health_returns_503_when_redis_fails(client, monkeypatch):
    monkeypatch.setattr(views, "_check_redis", lambda: False)

    response = client.get(reverse("core:health"))

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "db": "ok",
        "redis": "error",
    }


@pytest.mark.django_db
def test_create_superuser_works_with_automatic_username():
    su = User.objects.create_superuser(
        email="super@garciamaia.com.br",
        full_name="Super Usuário",
        password="SuperPassword123!",
    )
    assert su.is_superuser is True
    assert su.is_staff is True
    assert su.username
    assert su.email == "super@garciamaia.com.br"
    assert su.check_password("SuperPassword123!") is True


@pytest.mark.django_db
def test_bootstrap_dev_is_idempotent():
    call_command("bootstrap_dev", "--with-sample-data")
    counts_first = (
        Organization.objects.count(),
        User.objects.count(),
        Membership.objects.count(),
        Client.objects.count(),
        Site.objects.count(),
        Asset.objects.count(),
    )

    call_command("bootstrap_dev", "--with-sample-data")
    counts_second = (
        Organization.objects.count(),
        User.objects.count(),
        Membership.objects.count(),
        Client.objects.count(),
        Site.objects.count(),
        Asset.objects.count(),
    )

    assert counts_first == counts_second
    assert counts_first[0] == 1
    assert counts_first[5] == 1
