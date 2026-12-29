from datetime import timedelta

import pytest
from django.conf import settings
from django.test import Client as DjangoTestClient
from django.urls import reverse
from django.utils import timezone

from apps.core.models import AccessLinkToken
from apps.core.services.access_links import generate_access_link


@pytest.mark.django_db
def test_generate_magic_link_stores_only_sha256_and_builds_wa_me(
    auth_client_factory, admin_a, tech_a, org_a
):
    admin_user, _ = admin_a
    _, tech_membership, phone = tech_a

    http_admin = auth_client_factory(admin_user, org_a)
    response = http_admin.post(
        reverse("core:team_generate_access_link", args=[tech_membership.pk]),
        {"phone_id": str(phone.pk)},
        HTTP_HX_REQUEST="true",
    )

    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert f"https://wa.me/{phone.whatsapp_digits}?text=" in body
    assert "/auth/link/" in body

    token_record = AccessLinkToken.objects.get(user=tech_membership.user)
    assert len(token_record.token_hash) == 64
    # Token puro retornado no HTML jamais é igual ao hash armazenado no banco
    assert token_record.token_hash not in body


@pytest.mark.django_db
def test_magic_link_get_does_not_consume_and_post_creates_30_day_session(
    admin_a, tech_a, org_a
):
    admin_user, _ = admin_a
    tech_user, tech_membership, phone = tech_a

    generated = generate_access_link(
        membership=tech_membership,
        phone=phone,
        created_by=admin_user,
    )
    consume_url = reverse("core:magic_link_consume", args=[generated.raw_token])
    anon = DjangoTestClient()

    # GET apenas valida e não consome (proteção contra preview do WhatsApp)
    get_resp = anon.get(consume_url)
    assert get_resp.status_code == 200
    assert get_resp["Referrer-Policy"] == "no-referrer"
    generated.token_obj.refresh_from_db()
    assert generated.token_obj.used_at is None

    # POST com definição opcional de PIN e confirmação divergente falha sem consumir o token
    mismatch_resp = anon.post(
        consume_url,
        {"new_pin": "1234", "new_pin_confirm": "9999"},
    )
    assert mismatch_resp.status_code == 400
    generated.token_obj.refresh_from_db()
    assert generated.token_obj.used_at is None

    # POST válido definindo PIN + confirmação autentica e cria sessão de 30 dias
    ok_resp = anon.post(
        consume_url,
        {"new_pin": "1234", "new_pin_confirm": "1234"},
    )
    assert ok_resp.status_code == 302
    assert ok_resp["Location"] == reverse("core:dashboard")

    generated.token_obj.refresh_from_db()
    tech_user.refresh_from_db()
    phone.refresh_from_db()

    assert generated.token_obj.used_at is not None
    assert phone.verified_at is not None
    assert tech_user.has_pin is True
    assert tech_user.pin_hash != "1234"
    assert tech_user.check_pin("1234") is True

    # Sessão persistente de 30 dias + organization_id salvo
    assert anon.session["organization_id"] == str(org_a.pk)
    assert abs(anon.session.get_expiry_age() - settings.MAGIC_LINK_SESSION_AGE_SECONDS) < 60

    # Reuso do mesmo token é rejeitado
    reuse_resp = DjangoTestClient().post(consume_url, {"pin": "1234"})
    assert reuse_resp.status_code == 400


@pytest.mark.django_db
def test_magic_link_rejects_expired_token(admin_a, tech_a):
    admin_user, _ = admin_a
    _, tech_membership, phone = tech_a

    generated = generate_access_link(
        membership=tech_membership,
        phone=phone,
        created_by=admin_user,
    )
    generated.token_obj.expires_at = timezone.now() - timedelta(minutes=1)
    generated.token_obj.save(update_fields=["expires_at"])

    url = reverse("core:magic_link_consume", args=[generated.raw_token])
    anon = DjangoTestClient()
    assert anon.get(url).status_code == 400
    assert anon.post(url, {}).status_code == 400


@pytest.mark.django_db
def test_pin_failure_persists_without_consuming_token_and_locks_after_5_attempts(
    admin_a, tech_a
):
    admin_user, _ = admin_a
    tech_user, tech_membership, phone = tech_a

    tech_user.set_pin("4321")
    tech_user.save(update_fields=["pin_hash", "pin_failed_attempts", "pin_locked_until", "updated_at"])

    generated = generate_access_link(
        membership=tech_membership,
        phone=phone,
        created_by=admin_user,
    )
    url = reverse("core:magic_link_consume", args=[generated.raw_token])
    anon = DjangoTestClient()

    # 4 erros consecutivos: contador persiste, token NÃO é consumido
    for expected_attempts in range(1, 5):
        resp = anon.post(url, {"pin": "0000"})
        assert resp.status_code == 400
        tech_user.refresh_from_db()
        generated.token_obj.refresh_from_db()
        assert tech_user.pin_failed_attempts == expected_attempts
        assert tech_user.is_pin_locked() is False
        assert generated.token_obj.used_at is None

    # 5º erro consecutivo dispara bloqueio de 15 minutos, ainda sem consumir o token
    fifth_resp = anon.post(url, {"pin": "0000"})
    assert fifth_resp.status_code == 429
    tech_user.refresh_from_db()
    generated.token_obj.refresh_from_db()
    assert tech_user.pin_failed_attempts == 5
    assert tech_user.is_pin_locked() is True
    assert generated.token_obj.used_at is None

    # Mesmo informando o PIN correto durante o bloqueio, acesso permanece negado
    blocked_resp = anon.post(url, {"pin": "4321"})
    assert blocked_resp.status_code == 429

    # Após expirar o bloqueio, o mesmo token (ainda válido) funciona com o PIN correto e zera falhas
    tech_user.pin_locked_until = timezone.now() - timedelta(minutes=1)
    tech_user.save(update_fields=["pin_locked_until"])

    ok_resp = anon.post(url, {"pin": "4321"})
    assert ok_resp.status_code == 302
    tech_user.refresh_from_db()
    generated.token_obj.refresh_from_db()
    assert tech_user.pin_failed_attempts == 0
    assert tech_user.pin_locked_until is None
    assert generated.token_obj.used_at is not None


@pytest.mark.django_db
def test_reset_pin_clears_hash_and_lock(auth_client_factory, admin_a, tech_a, org_a):
    admin_user, _ = admin_a
    tech_user, tech_membership, _ = tech_a

    tech_user.set_pin("9876")
    tech_user.pin_failed_attempts = 5
    tech_user.pin_locked_until = timezone.now() + timedelta(minutes=15)
    tech_user.save()

    http_admin = auth_client_factory(admin_user, org_a)
    resp = http_admin.post(reverse("core:team_reset_pin", args=[tech_membership.pk]))
    assert resp.status_code == 302

    tech_user.refresh_from_db()
    assert tech_user.pin_hash == ""
    assert tech_user.has_pin is False
    assert tech_user.pin_failed_attempts == 0
    assert tech_user.pin_locked_until is None
