import pytest
from django.urls import reverse

from apps.core import views


def test_home_returns_200_and_expected_title(client):
    response = client.get(reverse("core:home"))

    assert response.status_code == 200
    assert "text/html" in response["Content-Type"]
    assert "Toth Core — Ambiente de Desenvolvimento Online" in response.content.decode("utf-8")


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
