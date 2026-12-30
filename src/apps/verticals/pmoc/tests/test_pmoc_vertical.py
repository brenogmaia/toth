from __future__ import annotations

import ast
import io
import json
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as DjangoTestClient
from django.urls import reverse
from PIL import Image

from apps.core.models import Asset
from apps.core.services.branding import update_organization_logo
from apps.operations.models import ChecklistItem, ChecklistTemplate
from apps.verticals.registry import vertical_registry


def test_core_and_operations_do_not_import_pmoc_directly():
    """Garante desacoplamento inviolável: core e operations nunca importam apps.verticals.pmoc."""
    src_apps = Path(__file__).resolve().parents[3]
    for app_dir in (src_apps / "core", src_apps / "operations"):
        for py_file in app_dir.rglob("*.py"):
            if "tests" in py_file.parts or "migrations" in py_file.parts:
                continue
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert "pmoc" not in alias.name.lower(), (
                            f"Import direto proibido de PMOC em {py_file}: {alias.name}"
                        )
                elif isinstance(node, ast.ImportFrom):
                    module = (node.module or "").lower()
                    assert "pmoc" not in module, (
                        f"ImportFrom direto proibido de PMOC em {py_file}: {node.module}"
                    )


@pytest.mark.django_db
def test_vertical_isolation_when_pmoc_disabled(
    auth_client_factory, admin_plain, org_plain, plain_hierarchy
):
    admin_user, _ = admin_plain
    _, site_obj, asset_obj = plain_hierarchy
    http = auth_client_factory(admin_user, org_plain)

    assert vertical_registry.is_enabled(org_plain, "pmoc") is False

    # Nenhum campo PMOC no form de criação/edição de ativo
    create_html = http.get(reverse("core:asset_create")).content.decode("utf-8")
    assert "Especificações PMOC" not in create_html
    assert "vertical_pmoc-" not in create_html

    edit_html = http.get(reverse("core:asset_edit", args=[asset_obj.pk])).content.decode("utf-8")
    assert "Especificações PMOC" not in edit_html
    assert "vertical_pmoc-" not in edit_html

    # Nenhum card PMOC no detalhe da unidade
    site_html = http.get(reverse("core:site_detail", args=[site_obj.pk])).content.decode("utf-8")
    assert "Resumo de Carga Térmica PMOC" not in site_html

    # Nenhum botão de pacote PMOC na lista de checklists e POST retorna 404
    checklists_html = http.get(reverse("operations:checklist_list")).content.decode("utf-8")
    assert "Instalar Pacote PMOC" not in checklists_html

    resp_install = http.post(reverse("operations:checklist_install_pack", args=["pmoc"]))
    assert resp_install.status_code == 404


@pytest.mark.django_db
def test_pmoc_asset_specs_validation_persistence_metadata_preservation_and_detail_tr(
    auth_client_factory, admin_pmoc, org_pmoc, pmoc_hierarchy
):
    admin_user, _ = admin_pmoc
    _, site_obj, asset_obj = pmoc_hierarchy
    http = auth_client_factory(admin_user, org_pmoc)

    # 1. Form exibe campos PMOC com opção vazia nos selects
    get_resp = http.get(reverse("core:asset_edit", args=[asset_obj.pk]))
    assert get_resp.status_code == 200
    html = get_resp.content.decode("utf-8")
    assert "Especificações PMOC (Climatização)" in html
    assert '<option value=""' in html

    # 2. Valida capacity_btu <= 0 com erro claro
    bad_resp = http.post(
        reverse("core:asset_edit", args=[asset_obj.pk]),
        data={
            "site": str(site_obj.pk),
            "name": asset_obj.name,
            "code": asset_obj.code,
            "category": asset_obj.category,
            "status": Asset.Status.ACTIVE,
            "vertical_pmoc-equipment_type": "split_hi_wall",
            "vertical_pmoc-capacity_btu": "0",
        },
    )
    assert bad_resp.status_code == 200
    assert "inteiro positivo" in bad_resp.content.decode("utf-8")

    # 3. Salva campos tipados preservando chaves pré-existentes dentro e fora de metadata["pmoc"]
    ok_resp = http.post(
        reverse("core:asset_edit", args=[asset_obj.pk]),
        data={
            "site": str(site_obj.pk),
            "name": asset_obj.name,
            "code": asset_obj.code,
            "category": asset_obj.category,
            "status": Asset.Status.ACTIVE,
            "vertical_pmoc-equipment_type": "split_hi_wall",
            "vertical_pmoc-capacity_btu": "18000",
            "vertical_pmoc-environment": "Consultório 02",
            "vertical_pmoc-brand": "Daikin",
            "vertical_pmoc-model_name": "EcoSwing 18k",
            "vertical_pmoc-serial_number": "SN-DK-18001",
            "vertical_pmoc-refrigerant_gas": "R-32",
        },
    )
    assert ok_resp.status_code == 302

    asset_obj.refresh_from_db()
    assert asset_obj.metadata["legado_erp"] == "ERP-991"
    assert asset_obj.metadata["pmoc"]["custom_field_ext"] == "preservar"
    assert asset_obj.metadata["pmoc"]["equipment_type"] == "split_hi_wall"
    assert asset_obj.metadata["pmoc"]["capacity_btu"] == 18000
    assert asset_obj.metadata["pmoc"]["environment"] == "Consultório 02"
    assert asset_obj.metadata["pmoc"]["brand"] == "Daikin"
    assert asset_obj.metadata["pmoc"]["model_name"] == "EcoSwing 18k"
    assert asset_obj.metadata["pmoc"]["serial_number"] == "SN-DK-18001"
    assert asset_obj.metadata["pmoc"]["refrigerant_gas"] == "R-32"

    # 4. Reabrir edição renderiza capacity_btu sem separador de milhar (pt-br unlocalized)
    edit_again_html = http.get(reverse("core:asset_edit", args=[asset_obj.pk])).content.decode("utf-8")
    assert 'value="18000"' in edit_again_html

    # 5. Detalhe do ativo exibe BTU/h e TR formatados (18.000 BTU/h e 1,50 TR)
    detail_html = http.get(reverse("core:asset_detail", args=[asset_obj.pk])).content.decode("utf-8")
    assert "Split Hi-Wall" in detail_html
    assert "18.000 BTU/h" in detail_html
    assert "1,50 TR" in detail_html
    assert "Consultório 02" in detail_html
    assert "Daikin" in detail_html
    assert "R-32" in detail_html

    # 6. Criar novo ativo sem campos PMOC mantém metadata sem namespace "pmoc"
    resp_new = http.post(
        reverse("core:asset_create"),
        data={
            "site": str(site_obj.pk),
            "name": "Quadro Elétrico",
            "status": Asset.Status.ACTIVE,
        },
    )
    assert resp_new.status_code == 302
    quadro = Asset.objects.get(organization=org_pmoc, name="Quadro Elétrico")
    assert "pmoc" not in quadro.metadata


@pytest.mark.django_db
def test_pmoc_site_thermal_load_summary_calculation(
    auth_client_factory, admin_pmoc, org_pmoc, pmoc_hierarchy
):
    admin_user, _ = admin_pmoc
    _, site_obj, asset_obj = pmoc_hierarchy

    # Ativo 1 (active): 12.000 BTU/h
    asset_obj.metadata = {"pmoc": {"equipment_type": "split_hi_wall", "capacity_btu": 12000}}
    asset_obj.save(update_fields=["metadata", "updated_at"])

    # Ativo 2 (active): 24.000 BTU/h
    Asset.objects.create(
        organization=org_pmoc,
        site=site_obj,
        name="Split Recepção",
        status=Asset.Status.ACTIVE,
        metadata={"pmoc": {"equipment_type": "split_piso_teto", "capacity_btu": 24000}},
    )
    # Ativo 3 (maintenance -> entra na carga térmica instalada): 18.000 BTU/h
    Asset.objects.create(
        organization=org_pmoc,
        site=site_obj,
        name="Cassete Sala Reunião",
        status=Asset.Status.MAINTENANCE,
        metadata={"pmoc": {"equipment_type": "split_cassete", "capacity_btu": 18000}},
    )
    # Ativo 4 (status INACTIVE -> ignorado)
    Asset.objects.create(
        organization=org_pmoc,
        site=site_obj,
        name="Split Desativado Status",
        status=Asset.Status.INACTIVE,
        is_active=True,
        metadata={"pmoc": {"equipment_type": "split_hi_wall", "capacity_btu": 36000}},
    )
    # Ativo 5 (is_active=False -> ignorado)
    Asset.objects.create(
        organization=org_pmoc,
        site=site_obj,
        name="Split Removido Cadastro",
        status=Asset.Status.ACTIVE,
        is_active=False,
        metadata={"pmoc": {"equipment_type": "split_hi_wall", "capacity_btu": 60000}},
    )
    # Ativo 6 (sem dados PMOC -> ignorado)
    Asset.objects.create(
        organization=org_pmoc,
        site=site_obj,
        name="Bomba Hidráulica",
        status=Asset.Status.ACTIVE,
        metadata={"outro": "nao-pmoc"},
    )

    # Total esperado: 3 equipamentos, 54.000 BTU/h, 4,50 TR
    http = auth_client_factory(admin_user, org_pmoc)
    resp = http.get(reverse("core:site_detail", args=[site_obj.pk]))
    assert resp.status_code == 200
    html = resp.content.decode("utf-8")
    assert "Resumo de Carga Térmica PMOC" in html
    assert "54.000" in html
    assert "4,50" in html
    assert ">3<" in html


@pytest.mark.django_db
def test_pmoc_checklist_pack_idempotent_semantics_permissions_and_recurrence_prefill(
    auth_client_factory, admin_pmoc, manager_pmoc, tech_pmoc, org_pmoc, pmoc_hierarchy
):
    admin_user, _ = admin_pmoc
    manager_user, _ = manager_pmoc
    tech_user, _ = tech_pmoc
    _, _, asset_obj = pmoc_hierarchy

    http_admin = auth_client_factory(admin_user, org_pmoc)
    http_manager = auth_client_factory(manager_user, org_pmoc)
    http_tech = auth_client_factory(tech_user, org_pmoc)

    install_url = reverse("operations:checklist_install_pack", args=["pmoc"])

    # Técnico recebe 403
    assert http_tech.post(install_url).status_code == 403

    # Manager consegue instalar o pacote PMOC
    list_html = http_manager.get(reverse("operations:checklist_list")).content.decode("utf-8")
    assert "Instalar Pacote PMOC" in list_html

    resp_first = http_manager.post(install_url)
    assert resp_first.status_code == 302

    templates = list(ChecklistTemplate.objects.for_organization(org_pmoc).order_by("name"))
    assert len(templates) == 2

    monthly = ChecklistTemplate.objects.for_organization(org_pmoc).get(
        metadata__preset_key="pmoc_monthly"
    )
    semiannual = ChecklistTemplate.objects.for_organization(org_pmoc).get(
        metadata__preset_key="pmoc_semiannual"
    )

    assert monthly.metadata["vertical"] == "pmoc"
    assert monthly.metadata["suggested_interval_days"] == 30
    assert monthly.metadata["suggested_lead_time_days"] == 7
    assert semiannual.metadata["suggested_interval_days"] == 180
    assert semiannual.metadata["suggested_lead_time_days"] == 15

    # Regra semântica obrigatória: zero itens genéricos de "Observações"
    all_items = list(ChecklistItem.objects.filter(template__in=[monthly, semiannual]))
    assert len(all_items) == 16
    for item in all_items:
        assert "observa" not in item.label.lower()

    # Fotos obrigatórias nos itens de evaporadora e condensadora da semestral
    semi_photo_items = list(semiannual.items.filter(requires_photo=True).values_list("label", flat=True))
    assert len(semi_photo_items) == 2
    assert any("evaporadora" in lbl.lower() for lbl in semi_photo_items)
    assert any("condensadora" in lbl.lower() for lbl in semi_photo_items)

    # Customização manual do cliente + 2ª execução idempotente (não duplica nem sobrescreve)
    monthly.name = "PMOC Mensal Customizado pelo Cliente"
    monthly.save(update_fields=["name", "updated_at"])

    resp_second = http_admin.post(install_url)
    assert resp_second.status_code == 302
    assert ChecklistTemplate.objects.for_organization(org_pmoc).count() == 2
    monthly.refresh_from_db()
    assert monthly.name == "PMOC Mensal Customizado pelo Cliente"

    # Criação de RecurrencePlan expõe sugestões no json_script e aceita ?template=<pk>
    rec_resp = http_admin.get(
        f"{reverse('operations:recurrence_create')}?template={semiannual.pk}"
    )
    assert rec_resp.status_code == 200
    rec_html = rec_resp.content.decode("utf-8")
    assert 'id="recurrence-template-suggestions"' in rec_html
    assert 'value="180"' in rec_html
    assert 'value="15"' in rec_html
    assert json.dumps({"interval_days": 180, "lead_time_days": 15}) in rec_html or '"interval_days": 180' in rec_html

    # Quando POST falha validação (lead_time >= interval), valores digitados são preservados no form
    invalid_post = http_admin.post(
        reverse("operations:recurrence_create"),
        data={
            "name": "Plano Inválido",
            "asset": str(asset_obj.pk),
            "checklist_template": str(monthly.pk),
            "interval_days": "45",
            "lead_time_days": "50",
            "next_due_date": "2026-12-31",
            "is_active": "on",
            "metadata": "{}",
        },
    )
    assert invalid_post.status_code == 200
    invalid_html = invalid_post.content.decode("utf-8")
    assert 'value="45"' in invalid_html
    assert 'value="50"' in invalid_html


@pytest.mark.django_db
def test_public_passport_stateless_and_no_pmoc_rt_or_logo_leak(org_pmoc, pmoc_hierarchy):
    _, _, asset_obj = pmoc_hierarchy

    # Configura RT, dados institucionais, logo e atributos PMOC completos
    org_pmoc.settings = {
        "enabled_verticals": ["pmoc"],
        "technical_responsible": {
            "name": "ENG-RT-SECRETO-PMOC",
            "council_registration": "CREA-SP-999888777",
            "default_art_trt": "ART-SECRETA-12345",
            "phone": "+5511912345678",
            "email": "rt.secreto@example.com",
        },
        "institutional": {
            "email": "comercial.secreto@example.com",
            "phone": "+551130009999",
        },
    }
    org_pmoc.save(update_fields=["settings", "updated_at"])

    img = Image.new("RGBA", (200, 100), (10, 20, 30, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    update_organization_logo(
        org_pmoc,
        SimpleUploadedFile("logo.png", buf.getvalue(), content_type="image/png"),
    )

    asset_obj.metadata = {
        "pmoc": {
            "equipment_type": "split_hi_wall",
            "capacity_btu": 24000,
            "environment": "AMBIENTE-INTERNO-SECRETO",
            "brand": "MARCA-INTERNA-SECRETA",
            "serial_number": "SERIAL-INTERNO-SECRETO",
        }
    }
    asset_obj.save(update_fields=["metadata", "updated_at"])

    http = DjangoTestClient()
    resp = http.get(f"/{asset_obj.public_token}", HTTP_HOST="q.garciamaia.com.br")
    assert resp.status_code == 200
    assert len(resp.cookies) == 0
    assert "Set-Cookie" not in resp
    assert resp["X-Robots-Tag"] == "noindex, nofollow"
    assert resp["Cache-Control"] == "no-store"

    html = resp.content.decode("utf-8")
    for forbidden in [
        "ENG-RT-SECRETO-PMOC",
        "CREA-SP-999888777",
        "ART-SECRETA-12345",
        "rt.secreto@example.com",
        "comercial.secreto@example.com",
        "AMBIENTE-INTERNO-SECRETO",
        "MARCA-INTERNA-SECRETA",
        "SERIAL-INTERNO-SECRETO",
        "/media/organizations/",
    ]:
        assert forbidden not in html
