import logging

import redis
from django.conf import settings
from django.db import DatabaseError, connection
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET

from .decorators import tenant_login_required
from .models import Asset, Client, Membership, Site

logger = logging.getLogger(__name__)


def _check_database() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return True
    except DatabaseError:
        logger.exception("Falha na verificação de saúde do PostgreSQL.")
        return False
    except Exception:
        logger.exception("Erro inesperado na verificação de saúde do PostgreSQL.")
        return False


def _check_redis() -> bool:
    client = None
    try:
        client = redis.Redis.from_url(
            settings.REDIS_URL,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        return bool(client.ping())
    except redis.RedisError:
        logger.exception("Falha na verificação de saúde do Redis.")
        return False
    except Exception:
        logger.exception("Erro inesperado na verificação de saúde do Redis.")
        return False
    finally:
        if client is not None:
            client.close()


@require_GET
def health_check(request: HttpRequest) -> JsonResponse:
    db_ok = _check_database()
    redis_ok = _check_redis()
    healthy = db_ok and redis_ok

    payload = {
        "status": "ok" if healthy else "error",
        "db": "ok" if db_ok else "error",
        "redis": "ok" if redis_ok else "error",
    }
    return JsonResponse(payload, status=200 if healthy else 503)


@require_GET
@tenant_login_required
def dashboard(request: HttpRequest) -> HttpResponse:
    org = request.organization

    # Preparado para Fase 2: redireciona diretamente para o ativo quando vier do QR Code
    asset_token = (request.GET.get("asset_token") or "").strip()
    if asset_token:
        asset = Asset.objects.for_organization(org).filter(public_token=asset_token).first()
        if asset is not None:
            return redirect("core:asset_detail", pk=asset.pk)

    context = {
        "clients_count": Client.objects.for_organization(org).filter(is_active=True).count(),
        "sites_count": Site.objects.for_organization(org).filter(is_active=True).count(),
        "assets_count": Asset.objects.for_organization(org).filter(is_active=True).count(),
        "team_count": Membership.objects.for_organization(org).filter(is_active=True).count(),
        "recent_assets": (
            Asset.objects.for_organization(org)
            .select_related("site", "site__client")
            .filter(is_active=True)
            .order_by("-created_at")[:5]
        ),
        "asset_token_not_found": bool(asset_token),
    }
    return render(request, "core/dashboard.html", context)
