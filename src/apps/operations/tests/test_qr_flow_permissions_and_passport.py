from datetime import timedelta

import pytest
from django.core.management import call_command
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.core.services.access_links import generate_access_link
from apps.operations.models import (
    ChecklistItem,
    ChecklistTemplate,
    RecurrencePlan,
    WorkOrder,
    WorkOrderPhoto,
)
from apps.operations.services.timezones import get_organization_localdate
from apps.operations.services.work_orders import (
    add_work_order_photo,
    complete_work_order,
    create_work_order,
    save_work_order_execution,
    save_work_order_signature,
)

from .conftest import make_signature_data_url, make_test_jpeg_upload


@pytest.mark.django_db
def test_qr_asset_token_flow_early_preventive_and_cross_tenant_404(
    auth_client_factory,
    admin_a,
    admin_b,
    tech_a,
    org_a,
    org_b,
    hierarchy_a,
    hierarchy_b,
    sample_template_a,
):
    admin_a_user, _ = admin_a
    admin_b_user, _ = admin_b
    tech_user, tech_membership, tech_phone = tech_a
    _, site_a, asset_a = hierarchy_a
    _, _, asset_b = hierarchy_b

    http_tech = auth_client_factory(tech_user, org_a)
    http_admin_b = auth_client_factory(admin_b_user, org_b)

    # 1. Token da própria organização redireciona para atendimento rápido mobile-first
    resp = http_tech.get(f"/?asset_token={asset_a.public_token}")
    assert resp.status_code == 302
    assert resp["Location"] == reverse("operations:asset_quick_service", args=[asset_a.pk])

    # 2. Token de outra organização retorna 404 (nunca 200)
    assert http_admin_b.get(f"/?asset_token={asset_a.public_token}").status_code == 404
    assert http_tech.get(f"/?asset_token={asset_b.public_token}").status_code == 404
    assert http_tech.get("/?asset_token=token-inexistente").status_code == 404

    # 3. Cadeia inativa (unidade desativada) retorna 404
    site_a.is_active = False
    site_a.save(update_fields=["is_active", "updated_at"])
    assert http_tech.get(f"/?asset_token={asset_a.public_token}").status_code == 404
    site_a.is_active = True
    site_a.save(update_fields=["is_active", "updated_at"])

    # 4. Preventiva adiantada via QR Code (selecionando RecurrencePlan sem OS aberta)
    org_today = get_organization_localdate(org_a)
    early_plan = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Preventiva Semestral",
        interval_days=180,
        lead_time_days=15,
        next_due_date=org_today + timedelta(days=90),
    )

    quick_page = http_tech.get(reverse("operations:asset_quick_service", args=[asset_a.pk]))
    assert quick_page.status_code == 200
    assert "Preventiva Semestral" in quick_page.content.decode("utf-8")

    start_qr = http_tech.post(
        reverse("operations:asset_start_qr_work_order", args=[asset_a.pk]),
        data={"recurrence_plan": str(early_plan.pk)},
    )
    assert start_qr.status_code == 302
    qr_wo = WorkOrder.objects.get(recurrence_plan=early_plan)
    assert qr_wo.origin == WorkOrder.Origin.SCANNED_QR
    assert qr_wo.status == WorkOrder.Status.IN_PROGRESS
    assert qr_wo.checklist_template_id == sample_template_a.pk
    assert qr_wo.items.count() == sample_template_a.items.count()

    # 5. Retorno pós-login tradicional e pós-link mágico preservando ?asset_token=...
    anon = DjangoTestClient()
    next_target = f"/?asset_token={asset_a.public_token}"
    login_resp = anon.post(
        reverse("core:login"),
        data={
            "email": admin_a_user.email,
            "password": "Password123!",
            "next": next_target,
        },
    )
    assert login_resp.status_code == 302
    assert login_resp["Location"] == next_target

    anon_magic = DjangoTestClient()
    issued = generate_access_link(
        membership=tech_membership,
        phone=tech_phone,
        created_by=admin_a_user,
    )
    magic_url = f"{reverse('core:magic_link_consume', args=[issued.raw_token])}?next={next_target}"
    assert anon_magic.get(magic_url).status_code == 200
    magic_post = anon_magic.post(magic_url, data={"next": next_target})
    assert magic_post.status_code == 302
    assert magic_post["Location"] == next_target


@pytest.mark.django_db
def test_role_permissions_technician_receives_403_on_management_actions(
    auth_client_factory, tech_a, org_a, hierarchy_a, sample_template_a
):
    tech_user, _, _ = tech_a
    _, _, asset_a = hierarchy_a
    http_tech = auth_client_factory(tech_user, org_a)

    org_today = get_organization_localdate(org_a)
    plan = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Plano Gestão",
        interval_days=30,
        lead_time_days=7,
        next_due_date=org_today + timedelta(days=10),
    )
    wo = create_work_order(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        origin=WorkOrder.Origin.MANUAL_BACKOFFICE,
    )

    # Técnico PODE visualizar listas operacionais e detalhe da OS
    assert http_tech.get(reverse("operations:work_order_list")).status_code == 200
    assert http_tech.get(reverse("operations:recurrence_list")).status_code == 200
    assert http_tech.get(reverse("operations:work_order_detail", args=[wo.pk])).status_code == 200

    # Técnico recebe 403 em gestão de templates, planos, criação manual de OS e cancelamento
    forbidden_requests = [
        ("get", reverse("operations:checklist_list")),
        ("get", reverse("operations:checklist_create")),
        ("get", reverse("operations:checklist_edit", args=[sample_template_a.pk])),
        ("post", reverse("operations:checklist_toggle_active", args=[sample_template_a.pk])),
        ("get", reverse("operations:recurrence_create")),
        ("get", reverse("operations:recurrence_edit", args=[plan.pk])),
        ("post", reverse("operations:recurrence_toggle_active", args=[plan.pk])),
        ("post", reverse("operations:recurrence_run_now")),
        ("get", reverse("operations:work_order_create")),
        ("post", reverse("operations:work_order_cancel", args=[wo.pk])),
    ]
    for method, url in forbidden_requests:
        resp = getattr(http_tech, method)(url)
        assert resp.status_code == 403, f"Esperado 403 para {method.upper()} {url}, veio {resp.status_code}"


@pytest.mark.django_db
def test_public_passport_compliance_badges_no_cookies_no_leaks_and_q_blocks_operations(
    org_a, hierarchy_a, sample_template_a, admin_a, tech_a
):
    _, _, asset_a = hierarchy_a
    admin_user, _ = admin_a
    tech_user, _, _ = tech_a
    http = DjangoTestClient()

    def fetch_passport():
        resp = http.get(f"/{asset_a.public_token}", HTTP_HOST="q.garciamaia.com.br")
        assert resp.status_code == 200
        assert len(resp.cookies) == 0
        assert "Set-Cookie" not in resp
        assert resp["X-Robots-Tag"] == "noindex, nofollow"
        assert resp["Cache-Control"] == "no-store"
        return resp.content.decode("utf-8")

    # 1. Sem plano e sem execução
    html_no_plan = fetch_passport()
    assert "Sem plano/registro" in html_no_plan
    assert "Sem registro" in html_no_plan

    # 2. Com plano em dia
    org_today = get_organization_localdate(org_a)
    plan_ok = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Plano Interno Secreto 1",
        interval_days=30,
        lead_time_days=7,
        next_due_date=org_today + timedelta(days=20),
    )
    assert "Em dia" in fetch_passport()

    # 3. Adiciona plano vencendo -> prioridade fail-safe mostra "Vencendo"
    plan_due = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Plano Interno Secreto 2",
        interval_days=30,
        lead_time_days=7,
        next_due_date=org_today + timedelta(days=3),
    )
    assert "Vencendo" in fetch_passport()

    # 4. Plano vencido -> prioridade fail-safe mostra "Vencido"
    plan_due.next_due_date = org_today - timedelta(days=2)
    plan_due.save(update_fields=["next_due_date", "updated_at"])
    assert "Vencido" in fetch_passport()

    # 5. Conclui uma OS com foto, assinatura, GPS e notas técnicas e garante zero vazamento
    wo = create_work_order(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        assigned_to=tech_user,
    )
    items = list(wo.items.order_by("order"))
    save_work_order_execution(
        work_order=wo,
        user=tech_user,
        item_payloads={
            str(items[0].pk): {"value": "ok", "observation": "OBS-SECRETA-ITEM"},
            str(items[1].pk): {"value": "true", "observation": ""},
            str(items[2].pk): {"value": "42", "observation": ""},
        },
        notes="NOTA-TECNICA-CONFIDENCIAL-NAO-VAZAR",
        latitude="-23.550520",
        longitude="-46.633308",
        geo_accuracy_m="8.5",
    )
    photo = add_work_order_photo(
        work_order=wo,
        uploaded_file=make_test_jpeg_upload(width=600, height=400, orientation=None),
        uploaded_by=tech_user,
        work_order_item=items[0],
        caption="LEGENDA-SECRETA-FOTO",
    )
    save_work_order_signature(
        work_order=wo,
        user=tech_user,
        signer_name="ASSINANTE-SECRETO-LOCAL",
        signer_document="999.888.777-66",
        signature_data_url=make_signature_data_url(),
    )
    complete_work_order(wo, admin_user)

    html_after = fetch_passport()
    assert "Sem registro" not in html_after
    # Nenhum dado operacional privado vaza no passaporte público
    for forbidden in [
        "NOTA-TECNICA-CONFIDENCIAL-NAO-VAZAR",
        "OBS-SECRETA-ITEM",
        "LEGENDA-SECRETA-FOTO",
        "ASSINANTE-SECRETO-LOCAL",
        "999.888.777-66",
        tech_user.full_name,
        admin_user.full_name,
        "-23.550520",
        "-46.633308",
        "Plano Interno Secreto",
        str(photo.pk),
        "/operations/media/",
    ]:
        assert forbidden not in html_after

    # 6. Host público q.garciamaia.com.br bloqueia rotas /operations/... incluindo mídia (404 stateless)
    for blocked_path in [
        "/operations/work-orders/",
        f"/operations/work-orders/{wo.pk}/",
        reverse("operations:media_work_order_photo", args=[photo.pk]),
        reverse("operations:media_work_order_signature", args=[wo.pk]),
    ]:
        resp_blocked = http.get(blocked_path, HTTP_HOST="q.garciamaia.com.br")
        assert resp_blocked.status_code == 404
        assert len(resp_blocked.cookies) == 0


@pytest.mark.django_db
def test_bootstrap_dev_sample_data_operations_is_idempotent():
    call_command("bootstrap_dev", "--with-sample-data")
    first_counts = (
        ChecklistTemplate.objects.count(),
        ChecklistItem.objects.count(),
        RecurrencePlan.objects.count(),
        WorkOrder.objects.count(),
    )
    assert first_counts == (3, 20, 1, 1)

    call_command("bootstrap_dev", "--with-sample-data")
    second_counts = (
        ChecklistTemplate.objects.count(),
        ChecklistItem.objects.count(),
        RecurrencePlan.objects.count(),
        WorkOrder.objects.count(),
    )
    assert second_counts == first_counts
