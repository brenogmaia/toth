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
    assert resp_sig_a["Cache-Control"] == "private, no-store"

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


@pytest.mark.django_db
def test_signature_replacement_updates_bytes_removes_old_file_and_disables_cache(
    auth_client_factory,
    tech_a,
    org_a,
    hierarchy_a,
    sample_template_a,
    django_capture_on_commit_callbacks,
):
    tech_user, _, _ = tech_a
    _, _, asset_a = hierarchy_a
    http_tech = auth_client_factory(tech_user, org_a)

    wo = create_work_order(
        organization=org_a,
        asset=asset_a,
        origin=WorkOrder.Origin.SCANNED_QR,
        checklist_template=sample_template_a,
        assigned_to=tech_user,
    )
    sig_save_url = reverse("operations:work_order_signature_save", args=[wo.pk])
    sig_media_url = reverse("operations:media_work_order_signature", args=[wo.pk])
    detail_url = reverse("operations:work_order_detail", args=[wo.pk])

    # 1ª assinatura
    resp1 = http_tech.post(
        sig_save_url,
        data={
            "signer_name": "Responsável Primeiro",
            "signer_document": "111.111.111-11",
            "signature_data": make_signature_data_url(variant=1),
        },
    )
    assert resp1.status_code == 302
    wo.refresh_from_db()
    first_path = Path(wo.signature_image.path)
    first_signed_at = wo.signed_at
    assert first_path.is_file()

    media_resp1 = http_tech.get(sig_media_url)
    assert media_resp1.status_code == 200
    assert media_resp1["Cache-Control"] == "private, no-store"
    bytes_first = b"".join(media_resp1.streaming_content)

    html1 = http_tech.get(detail_url).content.decode("utf-8")
    expected_v1 = f"{int(first_signed_at.timestamp())}{first_signed_at.strftime('%f')}"
    assert f"{sig_media_url}?v={expected_v1}" in html1

    # 2ª assinatura (substituição)
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        resp2 = http_tech.post(
            sig_save_url,
            data={
                "signer_name": "Responsável Substituto",
                "signer_document": "222.222.222-22",
                "signature_data": make_signature_data_url(variant=2),
            },
        )
    assert resp2.status_code == 302
    assert len(callbacks) == 1

    wo.refresh_from_db()
    second_path = Path(wo.signature_image.path)
    assert second_path.is_file()
    assert second_path != first_path
    assert not first_path.exists()
    assert wo.signer_name == "Responsável Substituto"
    assert wo.signed_at >= first_signed_at

    media_resp2 = http_tech.get(sig_media_url)
    assert media_resp2.status_code == 200
    assert media_resp2["Cache-Control"] == "private, no-store"
    bytes_second = b"".join(media_resp2.streaming_content)
    assert bytes_second != bytes_first

    html2 = http_tech.get(detail_url).content.decode("utf-8")
    expected_v2 = f"{int(wo.signed_at.timestamp())}{wo.signed_at.strftime('%f')}"
    assert expected_v2 != expected_v1
    assert f"{sig_media_url}?v={expected_v2}" in html2


@pytest.mark.django_db
def test_numeric_input_and_gps_render_unlocalized_under_pt_br(
    auth_client_factory,
    tech_a,
    org_a,
    hierarchy_a,
    sample_template_a,
):
    tech_user, _, _ = tech_a
    _, _, asset_a = hierarchy_a
    http_tech = auth_client_factory(tech_user, org_a)

    wo = create_work_order(
        organization=org_a,
        asset=asset_a,
        origin=WorkOrder.Origin.SCANNED_QR,
        checklist_template=sample_template_a,
        assigned_to=tech_user,
    )
    item_num = wo.items.get(item_type="number")
    save_url = reverse("operations:work_order_save", args=[wo.pk])
    detail_url = reverse("operations:work_order_detail", args=[wo.pk])

    # 1. Inteiro (1234) + GPS com ponto decimal -> renderiza value="1234" sem .0000 nem vírgula
    resp_int = http_tech.post(
        save_url,
        data={
            f"item_{item_num.pk}_value": "1234",
            "latitude": "-23.550520",
            "longitude": "-46.633308",
            "geo_accuracy_m": "14.20",
        },
    )
    assert resp_int.status_code == 302
    html_int = http_tech.get(detail_url).content.decode("utf-8")
    assert 'value="1234"' in html_int
    assert 'value="1234,0000"' not in html_int
    assert 'value="1234.0000"' not in html_int
    assert 'inputmode="decimal"' in html_int
    assert 'href="https://www.google.com/maps?q=-23.550520,-46.633308"' in html_int
    assert "-23,550520" not in html_int

    # 2. Decimal enviado com vírgula ("12,5") -> salvo corretamente e renderizado como value="12.5"
    resp_comma = http_tech.post(
        save_url,
        data={f"item_{item_num.pk}_value": "12,5"},
    )
    assert resp_comma.status_code == 302
    item_num.refresh_from_db()
    assert item_num.number_value == Decimal("12.5000")

    html_comma = http_tech.get(detail_url).content.decode("utf-8")
    assert 'value="12.5"' in html_comma
    assert 'value="12,5"' not in html_comma
    assert 'value="12,5000"' not in html_comma

    # 3. Decimal enviado com ponto ("7.25") -> renderizado como value="7.25"
    resp_dot = http_tech.post(
        save_url,
        data={f"item_{item_num.pk}_value": "7.25"},
    )
    assert resp_dot.status_code == 302
    html_dot = http_tech.get(detail_url).content.decode("utf-8")
    assert 'value="7.25"' in html_dot
    assert 'value="7,25"' not in html_dot


@pytest.mark.django_db
def test_consolidated_photo_gallery_displays_item_and_general_photos_with_badges(
    auth_client_factory,
    tech_a,
    org_a,
    hierarchy_a,
    sample_template_a,
):
    tech_user, _, _ = tech_a
    _, _, asset_a = hierarchy_a
    http_tech = auth_client_factory(tech_user, org_a)

    wo = create_work_order(
        organization=org_a,
        asset=asset_a,
        origin=WorkOrder.Origin.SCANNED_QR,
        checklist_template=sample_template_a,
        assigned_to=tech_user,
    )
    first_item = wo.items.order_by("order").first()
    upload_url = reverse("operations:work_order_photo_upload", args=[wo.pk])
    detail_url = reverse("operations:work_order_detail", args=[wo.pk])

    # 1. Foto vinculada ao item #1
    resp_item_photo = http_tech.post(
        upload_url,
        data={
            "image": make_test_jpeg_upload(width=800, height=600, orientation=None),
            "work_order_item_id": str(first_item.pk),
            "caption": "Estado físico geral",
        },
    )
    assert resp_item_photo.status_code == 302

    # 2. Foto geral com legenda vazia (continua 100% opcional)
    resp_general_photo = http_tech.post(
        upload_url,
        data={
            "image": make_test_jpeg_upload(width=800, height=600, orientation=None),
            "work_order_item_id": "",
            "caption": "",
        },
    )
    assert resp_general_photo.status_code == 302

    photos = list(WorkOrderPhoto.objects.for_organization(org_a).filter(work_order=wo).order_by("created_at"))
    assert len(photos) == 2
    item_photo, general_photo = photos
    assert general_photo.caption == ""

    html = http_tech.get(detail_url).content.decode("utf-8")
    assert "Evidências Fotográficas (2)" in html
    assert 'id="id_photo_caption"' in html
    assert 'data-caption="Evidência geral"' in html
    assert f'data-caption="{first_item.label}"' in html

    # Extrai o bloco da galeria consolidada e garante que ambas as fotos e suas badges aparecem lá
    gallery_marker = 'id="work-order-photo-gallery"'
    assert gallery_marker in html
    gallery_section = html.split(gallery_marker, 1)[1].split("</section>", 1)[0]

    item_photo_url = reverse("operations:media_work_order_photo", args=[item_photo.pk])
    general_photo_url = reverse("operations:media_work_order_photo", args=[general_photo.pk])
    assert item_photo_url in gallery_section
    assert general_photo_url in gallery_section
    assert f"#{first_item.order} {first_item.label}" in gallery_section
    assert "Geral" in gallery_section
    assert "Sem legenda" in gallery_section
