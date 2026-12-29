from __future__ import annotations

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .forms import LoginForm
from .models import Membership
from .services.access_links import consume_access_link, inspect_access_link


def _get_safe_redirect(request: HttpRequest, fallback: str = "/") -> str:
    candidate = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if candidate and url_has_allowed_host_and_scheme(
        url=candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback


@never_cache
@require_http_methods(["GET", "POST"])
def login_view(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated and getattr(request, "organization", None) is not None:
        return redirect("core:dashboard")

    next_url = _get_safe_redirect(request, fallback="/")
    form = LoginForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].strip().lower()
        password = form.cleaned_data["password"]
        user = authenticate(request, email=email, password=password)

        if user is None:
            form.add_error(None, "E-mail ou senha inválidos.")
        else:
            membership = (
                Membership.objects.select_related("organization")
                .filter(
                    user=user,
                    is_active=True,
                    organization__is_active=True,
                )
                .order_by("created_at")
                .first()
            )
            if membership is None:
                form.add_error(
                    None,
                    "Seu usuário não possui vínculo ativo com nenhuma organização.",
                )
            else:
                login(request, user)
                request.session["organization_id"] = str(membership.organization_id)
                return redirect(next_url)

    return render(
        request,
        "core/auth/login.html",
        {
            "form": form,
            "next": next_url if next_url != "/" else "",
        },
    )


@require_POST
def logout_view(request: HttpRequest) -> HttpResponse:
    logout(request)
    messages.info(request, "Você saiu do sistema com segurança.")
    return redirect("core:login")


@never_cache
@require_http_methods(["GET", "POST"])
def magic_link_consume_view(request: HttpRequest, raw_token: str) -> HttpResponse:
    next_url = _get_safe_redirect(request, fallback="/")

    if request.method == "GET":
        inspection = inspect_access_link(raw_token)
        if not inspection.valid:
            response = render(
                request,
                "core/auth/magic_link_invalid.html",
                {"reason": inspection.reason},
                status=400,
            )
            response["Referrer-Policy"] = "no-referrer"
            return response

        response = render(
            request,
            "core/auth/magic_link.html",
            {
                "target_user": inspection.user,
                "organization": inspection.organization,
                "has_pin": inspection.user.has_pin,
                "pin_locked_minutes": inspection.pin_locked_minutes,
                "error_message": "",
                "next": next_url if next_url != "/" else "",
            },
        )
        response["Referrer-Policy"] = "no-referrer"
        return response

    # POST: consome o token atomicamente
    pin = request.POST.get("pin", "")
    new_pin = request.POST.get("new_pin", "")
    new_pin_confirm = request.POST.get("new_pin_confirm", "")

    result = consume_access_link(
        raw_token=raw_token,
        pin=pin,
        new_pin=new_pin,
        new_pin_confirm=new_pin_confirm,
    )

    if result.ok and result.user is not None and result.organization is not None:
        login(
            request,
            result.user,
            backend="django.contrib.auth.backends.ModelBackend",
        )
        request.session["organization_id"] = str(result.organization.pk)
        request.session.set_expiry(settings.MAGIC_LINK_SESSION_AGE_SECONDS)
        messages.success(
            request,
            f"Bem-vindo(a), {result.user.full_name}! Sessão ativa por 30 dias.",
        )
        response = redirect(next_url)
        response["Referrer-Policy"] = "no-referrer"
        return response

    recoverable_errors = {"invalid_pin", "pin_locked", "pin_mismatch", "invalid_new_pin"}
    if result.error_code in recoverable_errors and result.user is not None:
        status_code = 429 if result.error_code == "pin_locked" else 400
        response = render(
            request,
            "core/auth/magic_link.html",
            {
                "target_user": result.user,
                "organization": result.organization,
                "has_pin": result.user.has_pin,
                "pin_locked_minutes": result.pin_locked_minutes,
                "error_message": result.message,
                "next": next_url if next_url != "/" else "",
            },
            status=status_code,
        )
        response["Referrer-Policy"] = "no-referrer"
        return response

    response = render(
        request,
        "core/auth/magic_link_invalid.html",
        {"reason": result.message},
        status=400,
    )
    response["Referrer-Policy"] = "no-referrer"
    return response
