import logging

import redis
from django.conf import settings
from django.db import DatabaseError, connection
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.http import require_GET

logger = logging.getLogger(__name__)

HOME_HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Toth Core</title>
    <style>
        body {
            font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
            background: #f8fafc;
            color: #0f172a;
            display: flex;
            align-items: center;
            justify-content: center;
            min-height: 100vh;
            margin: 0;
        }
        main {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 2rem 2.5rem;
            box-shadow: 0 4px 16px rgba(15, 23, 42, 0.06);
            text-align: center;
        }
        h1 {
            font-size: 1.5rem;
            margin: 0 0 0.5rem;
        }
        p {
            margin: 0;
            color: #475569;
            font-size: 0.95rem;
        }
        .badge {
            display: inline-block;
            margin-top: 1rem;
            padding: 0.25rem 0.75rem;
            border-radius: 9999px;
            background: #dcfce7;
            color: #166534;
            font-weight: 600;
            font-size: 0.85rem;
        }
    </style>
</head>
<body>
    <main>
        <h1>Toth Core — Ambiente de Desenvolvimento Online</h1>
        <p>Monólito modular operacional.</p>
        <span class="badge">Status: Online</span>
    </main>
</body>
</html>
"""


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
def home(request: HttpRequest) -> HttpResponse:
    return HttpResponse(HOME_HTML, content_type="text/html; charset=utf-8")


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
