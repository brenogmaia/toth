from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect


def tenant_login_required(view_func):
    """Exige usuário autenticado com organização e membership ativas no request."""

    @wraps(view_func)
    def _wrapped(request: HttpRequest, *args, **kwargs):
        if (
            not request.user.is_authenticated
            or getattr(request, "organization", None) is None
            or getattr(request, "membership", None) is None
        ):
            query = {}
            full_path = request.get_full_path()
            if full_path and full_path != "/":
                query["next"] = full_path
            login_url = settings.LOGIN_URL
            if query:
                login_url = f"{login_url}?{urlencode(query)}"
            if request.headers.get("HX-Request") == "true":
                return HttpResponse(status=401, headers={"HX-Redirect": login_url})
            return redirect(login_url)
        return view_func(request, *args, **kwargs)

    return _wrapped


def role_required(*allowed_roles: str):
    """Restringe acesso da view aos papéis informados na organização ativa."""

    def decorator(view_func):
        @tenant_login_required
        @wraps(view_func)
        def _wrapped(request: HttpRequest, *args, **kwargs):
            membership = getattr(request, "membership", None)
            if membership is None or membership.role not in allowed_roles:
                raise PermissionDenied("Você não possui permissão para acessar este recurso.")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator
