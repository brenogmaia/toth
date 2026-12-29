import pytest
from django.conf import settings
from django.test import Client as DjangoTestClient
from django.urls import reverse


@pytest.mark.django_db
def test_public_qr_passport_on_q_host_is_stateless_and_redacts_private_data(
    sample_hierarchy_a, org_a
):
    client_a, site_a, asset_a = sample_hierarchy_a
    http = DjangoTestClient()

    # Testa sem barra final e com barra final e porta no cabeçalho Host
    for path, host in [
        (f"/{asset_a.public_token}", "q.garciamaia.com.br"),
        (f"/{asset_a.public_token}/", "q.garciamaia.com.br:443"),
        (f"/q/{asset_a.public_token}", "dev.garciamaia.com.br"),
        (f"/q/{asset_a.public_token}/", "dev.garciamaia.com.br"),
    ]:
        response = http.get(path, HTTP_HOST=host)
        html = response.content.decode("utf-8")

        assert response.status_code == 200
        # 100% stateless: nenhum cookie emitido (nem sessionid, nem csrftoken)
        assert len(response.cookies) == 0
        assert "Set-Cookie" not in response

        # Dados públicos permitidos presentes
        assert asset_a.name in html
        assert asset_a.code in html
        assert asset_a.category in html
        assert site_a.name in html
        assert client_a.name in html
        assert org_a.name in html
        assert "Acesso Técnico" in html
        assert f"{settings.APP_BASE_URL}/?asset_token={asset_a.public_token}" in html

        # Nenhum dado privado vaza no HTML
        assert client_a.document not in html
        assert client_a.contact_phone not in html
        assert client_a.contact_name not in html
        assert org_a.document not in html
        assert "NAO-EXPOR-NO-PASSAPORTE" not in html
        assert "valor-confidencial-cli" not in html
        assert "valor-confidencial-site" not in html


@pytest.mark.django_db
def test_public_qr_passport_returns_404_for_invalid_or_inactive_and_blocks_private_routes_on_q(
    sample_hierarchy_a,
):
    _, _, asset_a = sample_hierarchy_a
    http = DjangoTestClient()

    # Token inexistente -> 404 stateless
    not_found = http.get("/token-inexistente-xyz", HTTP_HOST="q.garciamaia.com.br")
    assert not_found.status_code == 404
    assert len(not_found.cookies) == 0

    # Rotas privadas no subdomínio q. retornam 404 stateless
    for private_path in ["/", "/login/", "/clients/", "/team/", "/admin/"]:
        resp = http.get(private_path, HTTP_HOST="q.garciamaia.com.br")
        assert resp.status_code == 404, f"Esperado 404 em q.garciamaia.com.br{private_path}"
        assert len(resp.cookies) == 0

    # /health/ continua funcional em q.garciamaia.com.br
    health_resp = http.get("/health/", HTTP_HOST="q.garciamaia.com.br")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "ok"

    # Ativo desativado -> 404
    asset_a.is_active = False
    asset_a.save(update_fields=["is_active", "updated_at"])
    inactive_resp = http.get(f"/{asset_a.public_token}", HTTP_HOST="q.garciamaia.com.br")
    assert inactive_resp.status_code == 404


@pytest.mark.django_db
def test_asset_qr_svg_generation_and_download(
    auth_client_factory, admin_a, org_a, sample_hierarchy_a
):
    admin_user, _ = admin_a
    _, _, asset_a = sample_hierarchy_a
    http_a = auth_client_factory(admin_user, org_a)

    resp_inline = http_a.get(reverse("core:asset_qr_svg", args=[asset_a.pk]))
    assert resp_inline.status_code == 200
    assert resp_inline["Content-Type"] == "image/svg+xml"
    assert "<svg" in resp_inline.content.decode("utf-8")
    assert "Content-Disposition" not in resp_inline

    resp_download = http_a.get(f"{reverse('core:asset_qr_svg', args=[asset_a.pk])}?download=1")
    assert resp_download.status_code == 200
    assert resp_download["Content-Type"] == "image/svg+xml"
    assert "attachment;" in resp_download["Content-Disposition"]
    assert ".svg" in resp_download["Content-Disposition"]
