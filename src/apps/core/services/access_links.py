from __future__ import annotations

import math
import secrets
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core.models import AccessLinkToken, Membership, Organization, User, UserPhone
from apps.core.validators import validate_pin


@dataclass(frozen=True)
class GeneratedAccessLink:
    token_obj: AccessLinkToken
    raw_token: str
    magic_url: str
    whatsapp_url: str
    expires_at: object


@dataclass(frozen=True)
class AccessLinkInspection:
    valid: bool
    reason: str = ""
    token_obj: AccessLinkToken | None = None
    user: User | None = None
    organization: Organization | None = None
    membership: Membership | None = None
    pin_locked_minutes: int = 0


@dataclass(frozen=True)
class AccessLinkConsumptionResult:
    ok: bool
    error_code: str = ""
    message: str = ""
    user: User | None = None
    organization: Organization | None = None
    membership: Membership | None = None
    pin_locked_minutes: int = 0


def build_magic_link_url(raw_token: str) -> str:
    base_url = getattr(settings, "APP_BASE_URL", "https://dev.garciamaia.com.br").rstrip("/")
    return f"{base_url}/auth/link/{raw_token}/"


def build_whatsapp_share_url(phone: UserPhone, organization: Organization, magic_url: str) -> str:
    ttl_minutes = getattr(settings, "MAGIC_LINK_TTL_MINUTES", 30)
    text = (
        f"Olá! Segue seu link de acesso ao sistema Toth ({organization.name}). "
        f"Ele é de uso único e válido por {ttl_minutes} minutos: {magic_url}"
    )
    return f"https://wa.me/{phone.whatsapp_digits}?text={quote(text, safe='')}"


def generate_access_link(
    *,
    membership: Membership,
    phone: UserPhone,
    created_by: User,
    ttl_minutes: int | None = None,
) -> GeneratedAccessLink:
    if not membership.is_active or not membership.user.is_active or not membership.organization.is_active:
        raise ValidationError("O membro ou a organização não está ativo.")
    if phone.user_id != membership.user_id:
        raise ValidationError("O telefone selecionado não pertence a este membro.")
    if not phone.is_active:
        raise ValidationError("Selecione um telefone ativo para gerar o link de acesso.")

    ttl = ttl_minutes if ttl_minutes is not None else getattr(settings, "MAGIC_LINK_TTL_MINUTES", 30)
    raw_token = secrets.token_urlsafe(32)
    token_hash = AccessLinkToken.hash_token(raw_token)
    expires_at = timezone.now() + timedelta(minutes=ttl)

    token_obj = AccessLinkToken.objects.create(
        token_hash=token_hash,
        user=membership.user,
        organization=membership.organization,
        phone=phone,
        created_by=created_by,
        expires_at=expires_at,
    )

    magic_url = build_magic_link_url(raw_token)
    whatsapp_url = build_whatsapp_share_url(phone, membership.organization, magic_url)
    return GeneratedAccessLink(
        token_obj=token_obj,
        raw_token=raw_token,
        magic_url=magic_url,
        whatsapp_url=whatsapp_url,
        expires_at=expires_at,
    )


def _remaining_lock_minutes(user: User, now) -> int:
    if not user.pin_locked_until or user.pin_locked_until <= now:
        return 0
    delta_seconds = (user.pin_locked_until - now).total_seconds()
    return max(1, math.ceil(delta_seconds / 60))


def inspect_access_link(raw_token: str) -> AccessLinkInspection:
    """Valida o token sem consumi-lo (usado no GET para resistir a previews de link)."""
    if not raw_token:
        return AccessLinkInspection(valid=False, reason="Link de acesso inválido.")

    now = timezone.now()
    token_hash = AccessLinkToken.hash_token(raw_token)
    token_obj = (
        AccessLinkToken.objects.select_related("user", "organization", "phone")
        .filter(token_hash=token_hash)
        .first()
    )
    if token_obj is None:
        return AccessLinkInspection(valid=False, reason="Link de acesso inválido ou inexistente.")
    if token_obj.is_used:
        return AccessLinkInspection(valid=False, reason="Este link de acesso já foi utilizado.")
    if token_obj.is_expired(now=now):
        return AccessLinkInspection(valid=False, reason="Este link de acesso expirou.")
    if not token_obj.user.is_active or not token_obj.organization.is_active:
        return AccessLinkInspection(valid=False, reason="Seu acesso não está ativo.")
    if token_obj.phone is not None and not token_obj.phone.is_active:
        return AccessLinkInspection(
            valid=False,
            reason="O telefone vinculado a este link foi desativado.",
        )

    membership = Membership.objects.filter(
        user_id=token_obj.user_id,
        organization_id=token_obj.organization_id,
        is_active=True,
    ).first()
    if membership is None:
        return AccessLinkInspection(
            valid=False,
            reason="Seu vínculo com a organização não está ativo.",
        )

    return AccessLinkInspection(
        valid=True,
        token_obj=token_obj,
        user=token_obj.user,
        organization=token_obj.organization,
        membership=membership,
        pin_locked_minutes=_remaining_lock_minutes(token_obj.user, now),
    )


def consume_access_link(
    *,
    raw_token: str,
    pin: str = "",
    new_pin: str = "",
    new_pin_confirm: str = "",
) -> AccessLinkConsumptionResult:
    """
    Consome o link mágico de forma atômica.
    - Se o usuário já possui PIN e erra, `register_pin_failure()` é persistido (sem rollback)
      e `used_at` permanece `None` (token não é consumido).
    - Se o usuário não possui PIN e preenche um novo PIN opcional, exige confirmação igual e válida.
    """
    if not raw_token:
        return AccessLinkConsumptionResult(
            ok=False,
            error_code="invalid",
            message="Link de acesso inválido.",
        )

    now = timezone.now()
    token_hash = AccessLinkToken.hash_token(raw_token)

    with transaction.atomic():
        token_obj = (
            AccessLinkToken.objects.select_for_update(of=("self",))
            .select_related("organization", "phone")
            .filter(token_hash=token_hash)
            .first()
        )
        if token_obj is None:
            return AccessLinkConsumptionResult(
                ok=False,
                error_code="invalid",
                message="Link de acesso inválido ou inexistente.",
            )
        if token_obj.is_used:
            return AccessLinkConsumptionResult(
                ok=False,
                error_code="used",
                message="Este link de acesso já foi utilizado.",
            )
        if token_obj.is_expired(now=now):
            return AccessLinkConsumptionResult(
                ok=False,
                error_code="expired",
                message="Este link de acesso expirou.",
            )

        user = User.objects.select_for_update().get(pk=token_obj.user_id)
        organization = token_obj.organization

        if not user.is_active or not organization.is_active:
            return AccessLinkConsumptionResult(
                ok=False,
                error_code="inactive",
                message="Seu acesso ou organização não está ativo.",
            )
        if token_obj.phone is not None and not token_obj.phone.is_active:
            return AccessLinkConsumptionResult(
                ok=False,
                error_code="phone_inactive",
                message="O telefone vinculado a este link foi desativado.",
            )

        membership = Membership.objects.filter(
            user_id=user.pk,
            organization_id=organization.pk,
            is_active=True,
        ).first()
        if membership is None:
            return AccessLinkConsumptionResult(
                ok=False,
                error_code="membership_inactive",
                message="Seu vínculo com a organização não está ativo.",
            )

        if user.has_pin:
            if user.is_pin_locked(now=now):
                minutes = _remaining_lock_minutes(user, now)
                return AccessLinkConsumptionResult(
                    ok=False,
                    error_code="pin_locked",
                    message=(
                        f"PIN temporariamente bloqueado após tentativas inválidas. "
                        f"Aguarde {minutes} minuto(s) ou solicite redefinição à gestão."
                    ),
                    user=user,
                    organization=organization,
                    membership=membership,
                    pin_locked_minutes=minutes,
                )

            if not pin or not user.check_pin(pin):
                # Persiste incremento de falha/bloqueio sem dar rollback e SEM consumir o token
                user.register_pin_failure(now=now)
                if user.is_pin_locked(now=now):
                    minutes = _remaining_lock_minutes(user, now)
                    return AccessLinkConsumptionResult(
                        ok=False,
                        error_code="pin_locked",
                        message=(
                            f"PIN incorreto. Acesso por PIN bloqueado por {minutes} minuto(s) "
                            f"após {settings.PIN_MAX_FAILED_ATTEMPTS} tentativas inválidas."
                        ),
                        user=user,
                        organization=organization,
                        membership=membership,
                        pin_locked_minutes=minutes,
                    )
                remaining = max(0, settings.PIN_MAX_FAILED_ATTEMPTS - user.pin_failed_attempts)
                return AccessLinkConsumptionResult(
                    ok=False,
                    error_code="invalid_pin",
                    message=f"PIN incorreto. Restam {remaining} tentativa(s) antes do bloqueio temporário.",
                    user=user,
                    organization=organization,
                    membership=membership,
                )

            user.reset_pin_failures()
        else:
            cleaned_new_pin = (new_pin or "").strip()
            cleaned_confirm = (new_pin_confirm or "").strip()
            if cleaned_new_pin or cleaned_confirm:
                if cleaned_new_pin != cleaned_confirm:
                    return AccessLinkConsumptionResult(
                        ok=False,
                        error_code="pin_mismatch",
                        message="A confirmação do PIN não confere.",
                        user=user,
                        organization=organization,
                        membership=membership,
                    )
                try:
                    validate_pin(cleaned_new_pin)
                except ValidationError as exc:
                    return AccessLinkConsumptionResult(
                        ok=False,
                        error_code="invalid_new_pin",
                        message=exc.messages[0],
                        user=user,
                        organization=organization,
                        membership=membership,
                    )
                user.set_pin(cleaned_new_pin)
                user.save(
                    update_fields=[
                        "pin_hash",
                        "pin_failed_attempts",
                        "pin_locked_until",
                        "updated_at",
                    ]
                )

        # Invalida imediatamente o token após validação completa
        token_obj.used_at = now
        token_obj.save(update_fields=["used_at"])

        if token_obj.phone is not None and token_obj.phone.verified_at is None:
            token_obj.phone.verified_at = now
            token_obj.phone.save(update_fields=["verified_at", "updated_at"])

        return AccessLinkConsumptionResult(
            ok=True,
            user=user,
            organization=organization,
            membership=membership,
        )
