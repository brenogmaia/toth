from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseNotFound
from django.template.loader import render_to_string

from apps.operations.services.compliance import get_asset_compliance_summary

from .models import Asset


def public_asset_passport(request: HttpRequest, public_token: str) -> HttpResponse:
    """
    Passaporte público somente leitura e 100% stateless.
    Não utiliza sessão, autenticação, CSRF ou messages, e expõe apenas campos
    estritamente permitidos (lista branca).
    """
    asset = (
        Asset.objects.select_related("site", "site__client", "organization")
        .filter(
            public_token=public_token,
            is_active=True,
            site__is_active=True,
            site__client__is_active=True,
            organization__is_active=True,
        )
        .first()
    )

    if asset is None:
        response = HttpResponseNotFound(
            render_to_string("core/public/passport_not_found.html", {}),
            content_type="text/html; charset=utf-8",
        )
        response["X-Robots-Tag"] = "noindex, nofollow"
        response["Cache-Control"] = "no-store"
        return response

    app_base = getattr(settings, "APP_BASE_URL", "https://dev.garciamaia.com.br").rstrip("/")
    tech_access_url = f"{app_base}/?{urlencode({'asset_token': asset.public_token})}"
    compliance = get_asset_compliance_summary(asset)

    # Lista branca estrita: nunca passar fotos, assinaturas, GPS, notas, e-mails, documentos ou metadata interno
    passport_context = {
        "passport": {
            "asset_name": asset.name,
            "asset_code": asset.code,
            "asset_category": asset.category,
            "asset_status": asset.status,
            "asset_status_display": asset.get_status_display(),
            "site_name": asset.site.name,
            "client_name": asset.site.client.name,
            "organization_name": asset.organization.name,
            "compliance_status": compliance.status,
            "compliance_label": compliance.label,
            "last_completed_at_display": compliance.last_completed_local_str or "Sem registro",
            "tech_access_url": tech_access_url,
        }
    }

    html = render_to_string("core/public/passport.html", passport_context)
    response = HttpResponse(html, content_type="text/html; charset=utf-8")
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "no-store"
    return response
