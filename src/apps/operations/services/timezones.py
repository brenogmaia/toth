from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.utils import timezone


def get_organization_zoneinfo(organization) -> ZoneInfo:
    """Retorna o ZoneInfo configurado na organização com fallback seguro."""
    tz_name = getattr(organization, "timezone", None) or getattr(
        settings, "TIME_ZONE", "America/Sao_Paulo"
    )
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("America/Sao_Paulo")


def get_organization_localdate(organization, reference_dt: datetime | None = None) -> date:
    """Retorna a data local no fuso horário da organização."""
    dt = reference_dt or timezone.now()
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_default_timezone())
    return dt.astimezone(get_organization_zoneinfo(organization)).date()
