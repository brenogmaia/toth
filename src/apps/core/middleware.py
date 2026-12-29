from __future__ import annotations

import re

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseNotAllowed,
    HttpResponseNotFound,
)
from django.shortcuts import redirect

from .models import Membership

QR_ROOT_TOKEN_RE = re.compile(r"^/([A-Za-z0-9_-]+)/?$")
QR_PREFIX_TOKEN_RE = re.compile(r"^/q/([A-Za-z0-9_-]+)/?$")
HEALTH_PATHS = {"/health", "/health/"}

TENANT_EXEMPT_PREFIXES = (
    "/admin/",
    "/logout/",
    "/health/",
    "/auth/link/",
    "/static/",
)
TENANT_EXEMPT_EXACT = {"/admin", "/logout", "/health"}


class PublicQRHostMiddleware:
    """
    Intercepta o subdomínio público do QR Code (`q.garciamaia.com.br`) e o alias `/q/<token>`
    ANTES do `SessionMiddleware` e `CsrfViewMiddleware`, garantindo respostas 100% stateless
    (sem `Set-Cookie`) e isolamento estrito de rotas privadas no host público.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        host = request.get_host().split(":")[0].lower()
        qr_host = getattr(settings, "QR_HOST", "q.garciamaia.com.br").lower()
        path = request.path

        if host == qr_host:
            if path in HEALTH_PATHS:
                from .views import health_check

                return health_check(request)

            match = QR_ROOT_TOKEN_RE.match(path)
            if match:
                if request.method not in ("GET", "HEAD"):
                    return HttpResponseNotAllowed(["GET", "HEAD"])
                from .views_public import public_asset_passport

                return public_asset_passport(request, public_token=match.group(1))

            response = HttpResponseNotFound("Recurso não encontrado.", content_type="text/plain; charset=utf-8")
            response["X-Robots-Tag"] = "noindex, nofollow"
            return response

        prefix_match = QR_PREFIX_TOKEN_RE.match(path)
        if prefix_match:
            if request.method not in ("GET", "HEAD"):
                return HttpResponseNotAllowed(["GET", "HEAD"])
            from .views_public import public_asset_passport

            return public_asset_passport(request, public_token=prefix_match.group(1))

        return self.get_response(request)


class TenantContextMiddleware:
    """
    Anexa `request.organization` e `request.membership` em toda requisição autenticada e garante
    revogação instantânea da sessão no servidor caso `User`, `Membership` ou `Organization`
    tenham sido desativados.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def _is_exempt(self, path: str) -> bool:
        if path in TENANT_EXEMPT_EXACT:
            return True
        return any(path.startswith(prefix) for prefix in TENANT_EXEMPT_PREFIXES)

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request.organization = None
        request.membership = None

        if not request.user.is_authenticated or self._is_exempt(request.path):
            return self.get_response(request)

        org_id = request.session.get("organization_id")
        membership = None

        if request.user.is_active and org_id:
            membership = (
                Membership.objects.select_related("organization")
                .filter(
                    user_id=request.user.pk,
                    organization_id=org_id,
                    is_active=True,
                    organization__is_active=True,
                )
                .first()
            )

        if not request.user.is_active or membership is None:
            logout(request)
            request.organization = None
            request.membership = None
            if request.headers.get("HX-Request") == "true":
                return HttpResponse(status=401, headers={"HX-Redirect": settings.LOGIN_URL})
            messages.warning(
                request,
                "Sua sessão foi encerrada porque seu acesso ou organização não está mais ativo.",
            )
            return redirect(settings.LOGIN_URL)

        request.organization = membership.organization
        request.membership = membership
        return self.get_response(request)
