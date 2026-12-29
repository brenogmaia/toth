from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from PIL import Image

from apps.operations.models import RecurrencePlan, WorkOrder, WorkOrderPhoto
from apps.operations.services.timezones import get_organization_localdate
from apps.operations.services.work_orders import create_work_order

from .conftest import make_signature_data_url, make_test_jpeg_upload


@pytest.mark.django_db
def test_full_work_order_execution_pillow_compression_gps_signature_lock_and_media_isolation(
    auth_client_factory,
    admin_a,
    admin_b,
    tech_a,
    org_a,
    org_b,
    hierarchy_a,
    sample_template_a,
    django_capture_on_commit_callbacks,
):
    admin_a_user, _ = admin_a
    admin_b_user, _ = admin_b
    tech_user, tech_membership, _ = tech_a
    _, _, asset_a = hierarchy_a

    http_tech = auth_client_factory(tech_user, org_a)
    http_admin_a = auth_client_factory(admin_a_user, org_a)
    http_admin_b = auth_client_factory(admin_b_user, org_b)

    org_today = get_organization_localdate(org_a)
    plan = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Plano Mensal Teste",
        interval_days=30,
        lead_time_days=7,
        next_due_date=org_today + timedelta(days=2),
    )

    wo = create_work_order(
        organization=org_a,
        asset=asset_a,
        origin=WorkOrder.Origin.SCHEDULED_RECURRENCE,
        checklist_template=sample_template_a,
        recurrence_plan=plan,
        assigned_to=tech_user,
    )
    items = list(wo.items.order_by("order"))
    item_ok, item_bool, item_num, item_text = items

    # 1. Tentar concluir sem responder itens nem foto obrigatória -> 400
    resp_incomplete = http_tech.post(reverse("operations:work_order_complete", args=[wo.pk]))
    assert resp_incomplete.status_code == 400
    wo.refresh_from_db()
    assert wo.status == WorkOrder.Status.OPEN

    # 2. Faixa inválida de GPS é rejeitada pelo servidor -> 400
    resp_bad_gps = http_tech.post(
        reverse("operations:work_order_save", args=[wo.pk]),
        data={
            "latitude": "95.123456",
            "longitude": "-46.633308",
            "geo_accuracy_m": "10",
        },
    )
    assert resp_bad_gps.status_code == 400

    # 3. Salva respostas (incluindo False para boolean e 0 para número!) + GPS válido
    resp_save = http_tech.post(
        reverse("operations:work_order_save", args=[wo.pk]),
        data={
            f"item_{item_ok.pk}_value": "ok",
            f"item_{item_bool.pk}_value": "false",
            f"item_{item_num.pk}_value": "0",
            f"item_{item_text.pk}_value": "",
            "notes": "Relato técnico confidencial interno.",
            "latitude": "-23.550520",
            "longitude": "-46.633308",
            "geo_accuracy_m": "12.50",
        },
    )
    assert resp_save.status_code == 302
    wo.refresh_from_db()
    assert wo.status == WorkOrder.Status.IN_PROGRESS
    assert wo.started_at is not None
    assert wo.latitude == Decimal("-23.550520")
    assert wo.longitude == Decimal("-46.633308")
    assert wo.geo_accuracy_m == Decimal("12.50")
    assert wo.geo_captured_at is not None

    item_bool.refresh_from_db()
    item_num.refresh_from_db()
    assert item_bool.boolean_value is False
    assert item_bool.is_answered() is True
    assert item_num.number_value == Decimal("0")
    assert item_num.is_answered() is True

    # 4. Novo salvamento SEM GPS NÃO pode apagar nem sobrescrever coordenadas já gravadas
    previous_geo_at = wo.geo_captured_at
    resp_save_no_gps = http_tech.post(
        reverse("operations:work_order_save", args=[wo.pk]),
        data={
            f"item_{item_ok.pk}_value": "ok",
            f"item_{item_bool.pk}_value": "false",
            f"item_{item_num.pk}_value": "0",
            f"item_{item_text.pk}_value": "Atualizado no subsolo",
            "notes": "Relato técnico atualizado.",
            "latitude": "",
            "longitude": "",
            "geo_accuracy_m": "",
        },
    )
    assert resp_save_no_gps.status_code == 302
    wo.refresh_from_db()
    assert wo.latitude == Decimal("-23.550520")
    assert wo.longitude == Decimal("-46.633308")
    assert wo.geo_captured_at == previous_geo_at

    # Detalhe da OS exibe link Google Maps e precisão
    detail_html = http_tech.get(reverse("operations:work_order_detail", args=[wo.pk])).content.decode("utf-8")
    assert "https://www.google.com/maps?q=-23.550520,-46.633308" in detail_html
    assert "±12 m" in detail_html or "±13 m" in detail_html

    # 5. Ainda bloqueia conclusão pois falta foto obrigatória no item 1
    resp_missing_photo = http_tech.post(reverse("operations:work_order_complete", args=[wo.pk]))
    assert resp_missing_photo.status_code == 400

    # 6. Upload de foto JPEG grande (2400x1800) com EXIF Orientation=6 -> WebP <= 1600px sem EXIF
    upload = make_test_jpeg_upload(width=2400, height=1800, orientation=6)
    resp_photo = http_tech.post(
        reverse("operations:work_order_photo_upload", args=[wo.pk]),
        data={
            "image": upload,
            "work_order_item_id": str(item_ok.pk),
            "caption": "Evidência frontal",
        },
    )
    assert resp_photo.status_code == 302
    photo = WorkOrderPhoto.objects.for_organization(org_a).get(work_order=wo)
    assert photo.image.name.endswith(".webp")
    assert max(photo.width, photo.height) <= 1600
    # Orientation=6 rotaciona 2400x1800 -> retrato 1200x1600
    assert photo.height == 1600
    assert photo.width == 1200
    assert photo.file_size_bytes > 0

    with Image.open(photo.image.path) as saved_img:
        assert saved_img.format == "WEBP"
        assert len(saved_img.getexif()) == 0

    # Upload de foto extra + exclusão remove registro e arquivo físico (on_commit)
    resp_photo_tmp = http_tech.post(
        reverse("operations:work_order_photo_upload", args=[wo.pk]),
        data={"image": make_test_jpeg_upload(width=800, height=600, orientation=None)},
    )
    assert resp_photo_tmp.status_code == 302
    tmp_photo = WorkOrderPhoto.objects.filter(work_order=wo).exclude(pk=photo.pk).get()
    tmp_path = Path(tmp_photo.image.path)
    assert tmp_path.is_file()
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        resp_del_photo = http_tech.post(
            reverse("operations:work_order_photo_delete", args=[wo.pk, tmp_photo.pk])
        )
    assert resp_del_photo.status_code == 302
    assert len(callbacks) == 1
    assert not WorkOrderPhoto.objects.filter(pk=tmp_photo.pk).exists()
    assert not tmp_path.exists()

    # 7. Assinatura digital: exige signer_name e rejeita canvas em branco
    resp_sig_no_name = http_tech.post(
        reverse("operations:work_order_signature_save", args=[wo.pk]),
        data={"signer_name": "", "signature_data": make_signature_data_url()},
    )
    assert resp_sig_no_name.status_code == 400

    resp_sig_blank = http_tech.post(
        reverse("operations:work_order_signature_save", args=[wo.pk]),
        data={"signer_name": "Responsável Local", "signature_data": make_signature_data_url(blank=True)},
    )
    assert resp_sig_blank.status_code == 400

    resp_sig_ok = http_tech.post(
        reverse("operations:work_order_signature_save", args=[wo.pk]),
        data={
            "signer_name": "Carlos Responsável",
            "signer_document": "RG 12.345.678-9",
            "signature_data": make_signature_data_url(),
        },
    )
    assert resp_sig_ok.status_code == 302
    wo.refresh_from_db()
    assert wo.has_signature is True
    assert wo.signer_name == "Carlos Responsável"
    assert wo.signed_at is not None

    # 8. Isolamento multi-tenant das views de mídia + headers estritos
    photo_url = reverse("operations:media_work_order_photo", args=[photo.pk])
    sig_url = reverse("operations:media_work_order_signature", args=[wo.pk])

    resp_photo_a = http_admin_a.get(photo_url)
    assert resp_photo_a.status_code == 200
    assert resp_photo_a["Content-Type"] == "image/webp"
    assert resp_photo_a["X-Content-Type-Options"] == "nosniff"
    assert resp_photo_a["Cache-Control"] == "private, max-age=300"

    resp_sig_a = http_admin_a.get(sig_url)
    assert resp_sig_a.status_code == 200
    assert resp_sig_a["Content-Type"] == "image/png"
    assert resp_sig_a["X-Content-Type-Options"] == "nosniff"
    assert resp_sig_a["Cache-Control"] == "private, max-age=300"

    # Outro tenant recebe 404
    assert http_admin_b.get(photo_url).status_code == 404
    assert http_admin_b.get(sig_url).status_code == 404

    # Anônimo é redirecionado para login (nunca público)
    from django.test import Client as DjangoTestClient

    anon = DjangoTestClient()
    assert anon.get(photo_url).status_code == 302
    assert anon.get(sig_url).status_code == 302

    # 9. Desativar membership do técnico atribuído NÃO bloqueia conclusão por outro usuário (Ajuste 1)
    tech_membership.is_active = False
    tech_membership.save(update_fields=["is_active", "updated_at"])

    resp_complete = http_admin_a.post(reverse("operations:work_order_complete", args=[wo.pk]))
    assert resp_complete.status_code == 302
    wo.refresh_from_db()
    assert wo.status == WorkOrder.Status.COMPLETED
    assert wo.completed_at is not None
    assert wo.completed_by_id == admin_a_user.pk

    # Plano de recorrência recalculado corretamente
    plan.refresh_from_db()
    assert plan.last_completed_at == wo.completed_at
    expected_next_due = get_organization_localdate(org_a, wo.completed_at) + timedelta(
        days=plan.interval_days
    )
    assert plan.next_due_date == expected_next_due

    # 10. Travamento pós-conclusão (views retornam 409 e modelos rejeitam mutação)
    assert http_admin_a.post(reverse("operations:work_order_save", args=[wo.pk]), data={"notes": "hack"}).status_code == 409
    assert (
        http_admin_a.post(
            reverse("operations:work_order_photo_upload", args=[wo.pk]),
            data={"image": make_test_jpeg_upload(width=400, height=300, orientation=None)},
        ).status_code
        == 409
    )
    assert (
        http_admin_a.post(
            reverse("operations:work_order_photo_delete", args=[wo.pk, photo.pk])
        ).status_code
        == 409
    )
    assert (
        http_admin_a.post(
            reverse("operations:work_order_signature_save", args=[wo.pk]),
            data={"signer_name": "Outro", "signature_data": make_signature_data_url()},
        ).status_code
        == 409
    )
    assert http_admin_a.post(reverse("operations:work_order_cancel", args=[wo.pk])).status_code == 409

    with pytest.raises(ValidationError):
        wo.notes = "Mutação direta proibida"
        wo.save()

    with pytest.raises(ValidationError):
        item_ok.status_value = "nok"
        item_ok.save()

    with pytest.raises(ValidationError):
        photo.delete()

    # 11. Arquivo físico removido do disco -> view de mídia retorna 404 seguro
    Path(photo.image.path).unlink()
    assert http_admin_a.get(photo_url).status_code == 404
