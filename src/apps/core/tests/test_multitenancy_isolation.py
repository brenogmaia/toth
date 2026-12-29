import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.core.models import Asset, Client, Site


@pytest.mark.django_db
def test_tenant_a_cannot_access_or_mutate_tenant_b_resources(
    auth_client_factory,
    admin_a,
    admin_b,
    org_a,
    sample_hierarchy_b,
):
    admin_a_user, _ = admin_a
    _, admin_b_membership = admin_b
    client_b, site_b, asset_b = sample_hierarchy_b

    http_a = auth_client_factory(admin_a_user, org_a)

    # Leitura / Edição / Desativação de recursos do Tenant B sempre retornam 404
    for url in [
        reverse("core:client_detail", args=[client_b.pk]),
        reverse("core:client_edit", args=[client_b.pk]),
        reverse("core:site_detail", args=[site_b.pk]),
        reverse("core:site_edit", args=[site_b.pk]),
        reverse("core:asset_detail", args=[asset_b.pk]),
        reverse("core:asset_edit", args=[asset_b.pk]),
        reverse("core:asset_qr_svg", args=[asset_b.pk]),
        reverse("core:team_detail", args=[admin_b_membership.pk]),
        reverse("core:team_edit", args=[admin_b_membership.pk]),
    ]:
        assert http_a.get(url).status_code == 404, f"Esperado 404 em GET {url}"

    for url in [
        reverse("core:client_delete", args=[client_b.pk]),
        reverse("core:site_delete", args=[site_b.pk]),
        reverse("core:asset_delete", args=[asset_b.pk]),
        reverse("core:team_toggle_active", args=[admin_b_membership.pk]),
        reverse("core:team_reset_pin", args=[admin_b_membership.pk]),
    ]:
        assert http_a.post(url).status_code == 404, f"Esperado 404 em POST {url}"

    # Listas do Tenant A não exibem registros do Tenant B
    assert client_b.name not in http_a.get(reverse("core:client_list")).content.decode("utf-8")
    assert site_b.name not in http_a.get(reverse("core:site_list")).content.decode("utf-8")
    assert asset_b.name not in http_a.get(reverse("core:asset_list")).content.decode("utf-8")


@pytest.mark.django_db
def test_cross_tenant_foreign_key_integrity_is_blocked(org_a, org_b, sample_hierarchy_b):
    client_b, site_b, _ = sample_hierarchy_b

    with pytest.raises(ValidationError):
        Site.objects.create(
            organization=org_a,
            client=client_b,
            name="Unidade Cruzada Inválida",
        )

    with pytest.raises(ValidationError):
        Asset.objects.create(
            organization=org_a,
            site=site_b,
            name="Ativo Cruzado Inválido",
        )


@pytest.mark.django_db
def test_safe_logical_delete_blocks_when_active_children_exist(
    auth_client_factory,
    admin_a,
    org_a,
    sample_hierarchy_a,
):
    admin_user, _ = admin_a
    client_a, site_a, asset_a = sample_hierarchy_a
    http_a = auth_client_factory(admin_user, org_a)

    # GET em /delete/ não é permitido (405)
    assert http_a.get(reverse("core:client_delete", args=[client_a.pk])).status_code == 405
    assert http_a.get(reverse("core:site_delete", args=[site_a.pk])).status_code == 405
    assert http_a.get(reverse("core:asset_delete", args=[asset_a.pk])).status_code == 405

    # Não permite desativar cliente com unidade ativa nem unidade com ativo ativo
    http_a.post(reverse("core:client_delete", args=[client_a.pk]))
    client_a.refresh_from_db()
    assert client_a.is_active is True

    http_a.post(reverse("core:site_delete", args=[site_a.pk]))
    site_a.refresh_from_db()
    assert site_a.is_active is True

    # Desativa ativo logicamente (sem apagar do banco), depois unidade, depois cliente
    http_a.post(reverse("core:asset_delete", args=[asset_a.pk]))
    asset_a.refresh_from_db()
    assert asset_a.is_active is False
    assert asset_a.status == Asset.Status.INACTIVE

    http_a.post(reverse("core:site_delete", args=[site_a.pk]))
    site_a.refresh_from_db()
    assert site_a.is_active is False

    http_a.post(reverse("core:client_delete", args=[client_a.pk]))
    client_a.refresh_from_db()
    assert client_a.is_active is False
    assert Client.objects.filter(pk=client_a.pk).exists()
