from __future__ import annotations

import io
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as DjangoTestClient
from django.urls import reverse
from PIL import Image, ImageDraw

from apps.core.models import Asset, Client, Site


@pytest.fixture(autouse=True)
def isolated_media_root(settings, tmp_path):
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    settings.MEDIA_ROOT = media_dir
    return media_dir


def _make_png_with_transparency_and_exif(
    *, width: int = 1200, height: int = 600, palette_mode: bool = False
) -> SimpleUploadedFile:
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle([100, 100, width - 100, height - 100], fill=(15, 23, 42, 255))

    if palette_mode:
        # Converte para modo P com índice de transparência explícito
        paletted = img.convert("P", palette=Image.Palette.ADAPTIVE)
        paletted.info["transparency"] = paletted.getpixel((0, 0))
        target_img = paletted
    else:
        target_img = img

    exif = target_img.getexif()
    exif[0x010F] = "CameraSecreta"
    buf = io.BytesIO()
    target_img.save(buf, format="PNG", exif=exif.tobytes())
    return SimpleUploadedFile("logo_empresa.png", buf.getvalue(), content_type="image/png")


def _make_opaque_jpeg(*, width: int = 1000, height: int = 400) -> SimpleUploadedFile:
    img = Image.new("RGB", (width, height), (20, 90, 180))
    exif = img.getexif()
    exif[0x010F] = "CameraSecreta"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90, exif=exif.tobytes())
    return SimpleUploadedFile("logo_opaca.jpg", buf.getvalue(), content_type="image/jpeg")


@pytest.mark.django_db
def test_organization_settings_permissions_admin_manager_technician(
    auth_client_factory, admin_a, manager_a, tech_a, org_a
):
    admin_user, _ = admin_a
    manager_user, _ = manager_a
    tech_user, _, _ = tech_a

    http_admin = auth_client_factory(admin_user, org_a)
    http_manager = auth_client_factory(manager_user, org_a)
    http_tech = auth_client_factory(tech_user, org_a)

    settings_url = reverse("core:organization_settings")
    remove_logo_url = reverse("core:organization_logo_remove")

    # Técnico recebe 403 em GET e POST
    assert http_tech.get(settings_url).status_code == 403
    assert http_tech.post(settings_url, data={"name": "Hack"}).status_code == 403
    assert http_tech.post(remove_logo_url).status_code == 403

    # Manager pode visualizar em modo somente leitura, mas recebe 403 ao tentar editar/remover logo
    resp_mgr_get = http_manager.get(settings_url)
    assert resp_mgr_get.status_code == 200
    assert "Modo somente leitura" in resp_mgr_get.content.decode("utf-8")
    assert http_manager.post(settings_url, data={"name": "Tentativa"}).status_code == 403
    assert http_manager.post(remove_logo_url).status_code == 403

    # Admin pode visualizar e editar normalmente
    resp_admin_get = http_admin.get(settings_url)
    assert resp_admin_get.status_code == 200
    assert 'enctype="multipart/form-data"' in resp_admin_get.content.decode("utf-8")


@pytest.mark.django_db
def test_organization_settings_saves_rt_institutional_verticals_and_preserves_extra_keys(
    auth_client_factory, admin_a, org_a
):
    admin_user, _ = admin_a
    org_a.settings = {"chave_legada_externa": {"ativo": True, "versao": 2}}
    org_a.save(update_fields=["settings", "updated_at"])

    http_admin = auth_client_factory(admin_user, org_a)
    response = http_admin.post(
        reverse("core:organization_settings"),
        data={
            "name": "Garcia Maia Climatização Ltda",
            "document": "12.345.678/0001-99",
            "timezone": "America/Sao_Paulo",
            "institutional_trade_name": "Garcia Maia",
            "institutional_phone": "+551133334444",
            "institutional_email": "comercial@garciamaia.com.br",
            "institutional_address": "Av. Paulista, 1000 - São Paulo/SP",
            "institutional_website": "https://garciamaia.com.br",
            "rt_name": "Eng. Carlos Eduardo",
            "rt_title": "Engenheiro Mecânico",
            "rt_council_type": "CREA",
            "rt_council_registration": "CREA-SP 5069123456",
            "rt_default_art_trt": "ART 280272302600999",
            "rt_phone": "+5511999998888",
            "rt_email": "engenharia@garciamaia.com.br",
            "enabled_verticals": ["pmoc"],
        },
    )
    assert response.status_code == 302
    assert response["Location"] == reverse("core:organization_settings")

    org_a.refresh_from_db()
    assert org_a.name == "Garcia Maia Climatização Ltda"
    assert org_a.document == "12.345.678/0001-99"
    assert org_a.settings["chave_legada_externa"] == {"ativo": True, "versao": 2}
    assert org_a.settings["enabled_verticals"] == ["pmoc"]
    assert org_a.settings["institutional"]["trade_name"] == "Garcia Maia"
    assert org_a.settings["institutional"]["email"] == "comercial@garciamaia.com.br"
    assert org_a.settings["technical_responsible"]["name"] == "Eng. Carlos Eduardo"
    assert org_a.settings["technical_responsible"]["council_type"] == "CREA"
    assert org_a.settings["technical_responsible"]["council_registration"] == "CREA-SP 5069123456"
    assert org_a.settings["technical_responsible"]["default_art_trt"] == "ART 280272302600999"


@pytest.mark.django_db
def test_organization_logo_upload_transparency_no_exif_replace_remove_and_tenant_404(
    auth_client_factory,
    admin_a,
    admin_b,
    org_a,
    org_b,
    isolated_media_root,
    django_capture_on_commit_callbacks,
):
    admin_a_user, _ = admin_a
    admin_b_user, _ = admin_b
    http_a = auth_client_factory(admin_a_user, org_a)
    http_b = auth_client_factory(admin_b_user, org_b)

    base_payload = {
        "name": org_a.name,
        "document": org_a.document,
        "timezone": org_a.timezone,
        "enabled_verticals": [],
    }

    # 1. Upload de PNG em modo P com transparência + EXIF -> preservado em PNG RGBA sem EXIF
    with django_capture_on_commit_callbacks(execute=True):
        resp_upload = http_a.post(
            reverse("core:organization_settings"),
            data={**base_payload, "logo_file": _make_png_with_transparency_and_exif(palette_mode=True)},
        )
    assert resp_upload.status_code == 302
    org_a.refresh_from_db()
    assert org_a.has_logo
    first_logo_name = org_a.logo.name
    assert first_logo_name.startswith(f"orgs/{org_a.pk}/branding/")
    assert first_logo_name.endswith(".png")

    first_logo_path = Path(isolated_media_root) / first_logo_name
    assert first_logo_path.is_file()
    with Image.open(first_logo_path) as saved_img:
        assert saved_img.format == "PNG"
        assert saved_img.mode == "RGBA"
        assert saved_img.width <= 800
        assert saved_img.height <= 320
        assert len(saved_img.getexif()) == 0
        # Canto (0, 0) mantém transparência alfa = 0
        assert saved_img.getpixel((0, 0))[3] == 0

    # 2. Entrega autenticada com headers estritos + isolamento multi-tenant (404) + host q. (404)
    logo_url = reverse("core:organization_logo", args=[org_a.pk])
    resp_logo_a = http_a.get(logo_url)
    assert resp_logo_a.status_code == 200
    assert resp_logo_a["Content-Type"] == "image/png"
    assert resp_logo_a["X-Content-Type-Options"] == "nosniff"
    assert resp_logo_a["Cache-Control"] == "private, no-store"
    assert len(b"".join(resp_logo_a.streaming_content)) > 0

    # Organização B recebe 404 ao tentar acessar a logo da Organização A
    assert http_b.get(logo_url).status_code == 404

    # Host público q.garciamaia.com.br bloqueia com 404 stateless
    anon = DjangoTestClient()
    resp_q = anon.get(logo_url, HTTP_HOST="q.garciamaia.com.br")
    assert resp_q.status_code == 404
    assert len(resp_q.cookies) == 0

    # Preview na tela de settings inclui cache-busting ?v=...
    settings_html = http_a.get(reverse("core:organization_settings")).content.decode("utf-8")
    assert f"{logo_url}?v=" in settings_html

    # 3. Substituição por JPEG opaco -> salva WebP e remove arquivo anterior via on_commit
    with django_capture_on_commit_callbacks(execute=True):
        resp_replace = http_a.post(
            reverse("core:organization_settings"),
            data={**base_payload, "logo_file": _make_opaque_jpeg()},
        )
    assert resp_replace.status_code == 302
    org_a.refresh_from_db()
    second_logo_name = org_a.logo.name
    assert second_logo_name != first_logo_name
    assert second_logo_name.endswith(".webp")
    assert not first_logo_path.exists()
    second_logo_path = Path(isolated_media_root) / second_logo_name
    assert second_logo_path.is_file()

    resp_logo_webp = http_a.get(logo_url)
    assert resp_logo_webp.status_code == 200
    assert resp_logo_webp["Content-Type"] == "image/webp"
    assert len(b"".join(resp_logo_webp.streaming_content)) > 0

    # 4. Arquivo físico ausente no disco retorna 404 gracioso
    second_logo_path.unlink()
    assert http_a.get(logo_url).status_code == 404

    # 5. Reenviar e remover logo limpa campo e arquivo físico via on_commit
    with django_capture_on_commit_callbacks(execute=True):
        http_a.post(
            reverse("core:organization_settings"),
            data={**base_payload, "logo_file": _make_png_with_transparency_and_exif()},
        )
    org_a.refresh_from_db()
    third_logo_path = Path(isolated_media_root) / org_a.logo.name
    assert third_logo_path.is_file()

    with django_capture_on_commit_callbacks(execute=True):
        resp_remove = http_a.post(reverse("core:organization_logo_remove"))
    assert resp_remove.status_code == 302
    org_a.refresh_from_db()
    assert not org_a.has_logo
    assert not third_logo_path.exists()
    assert http_a.get(logo_url).status_code == 404

    # 6. Arquivo inválido (não imagem) rejeitado com erro de formulário sem quebrar
    bad_file = SimpleUploadedFile("fake.png", b"nao-eh-uma-imagem", content_type="image/png")
    resp_bad = http_a.post(
        reverse("core:organization_settings"),
        data={**base_payload, "logo_file": bad_file},
    )
    assert resp_bad.status_code == 200
    assert "Arquivo inválido" in resp_bad.content.decode("utf-8")


@pytest.mark.django_db
def test_core_forms_remove_raw_json_and_create_is_active_and_preserve_metadata(
    auth_client_factory, admin_a, org_a, sample_hierarchy_a
):
    admin_user, _ = admin_a
    client_obj, site_obj, asset_obj = sample_hierarchy_a
    http_admin = auth_client_factory(admin_user, org_a)

    # 1. Telas de criação e edição não expõem textarea metadata nem checkbox is_active
    for url in [
        reverse("core:client_create"),
        reverse("core:site_create"),
        reverse("core:asset_create"),
        reverse("core:client_edit", args=[client_obj.pk]),
        reverse("core:site_edit", args=[site_obj.pk]),
        reverse("core:asset_edit", args=[asset_obj.pk]),
    ]:
        html = http_admin.get(url).content.decode("utf-8")
        assert 'name="metadata"' not in html
        assert "Metadados (JSON)" not in html
        assert 'name="is_active"' not in html

    # 2. Criação nasce is_active=True automaticamente
    resp_new_client = http_admin.post(
        reverse("core:client_create"),
        data={"name": "Cliente Novo Limpo", "document": "55.555.555/0001-55"},
    )
    assert resp_new_client.status_code == 302
    new_client = Client.objects.get(organization=org_a, name="Cliente Novo Limpo")
    assert new_client.is_active is True

    resp_new_site = http_admin.post(
        reverse("core:site_create"),
        data={"client": str(new_client.pk), "name": "Unidade Nova Limpa"},
    )
    assert resp_new_site.status_code == 302
    new_site = Site.objects.get(organization=org_a, name="Unidade Nova Limpa")
    assert new_site.is_active is True

    resp_new_asset = http_admin.post(
        reverse("core:asset_create"),
        data={
            "site": str(new_site.pk),
            "name": "Ativo Novo Limpo",
            "status": Asset.Status.ACTIVE,
        },
    )
    assert resp_new_asset.status_code == 302
    new_asset = Asset.objects.get(organization=org_a, name="Ativo Novo Limpo")
    assert new_asset.is_active is True

    # 3. Edição preserva integralmente chaves pré-existentes em metadata (Client, Site, Asset)
    assert http_admin.post(
        reverse("core:client_edit", args=[client_obj.pk]),
        data={"name": "Cliente Alfa Editado", "document": client_obj.document},
    ).status_code == 302
    client_obj.refresh_from_db()
    assert client_obj.metadata == {"segredo_cliente": "valor-confidencial-cli"}

    assert http_admin.post(
        reverse("core:site_edit", args=[site_obj.pk]),
        data={"client": str(client_obj.pk), "name": "Unidade Centro Editada"},
    ).status_code == 302
    site_obj.refresh_from_db()
    assert site_obj.metadata == {"segredo_site": "valor-confidencial-site"}

    assert http_admin.post(
        reverse("core:asset_edit", args=[asset_obj.pk]),
        data={
            "site": str(site_obj.pk),
            "name": "Equipamento Alfa Editado",
            "status": Asset.Status.ACTIVE,
        },
    ).status_code == 302
    asset_obj.refresh_from_db()
    assert asset_obj.metadata == {"segredo_interno": "NAO-EXPOR-NO-PASSAPORTE"}

    # 4. Fluxo de desativação e guarda simétrica de reativação (Client -> Site -> Asset)
    assert http_admin.post(reverse("core:asset_delete", args=[new_asset.pk])).status_code == 302
    assert http_admin.post(reverse("core:site_delete", args=[new_site.pk])).status_code == 302
    assert http_admin.post(reverse("core:client_delete", args=[new_client.pk])).status_code == 302

    new_client.refresh_from_db()
    new_site.refresh_from_db()
    new_asset.refresh_from_db()
    assert not new_client.is_active and not new_site.is_active and not new_asset.is_active

    # Bloqueia reativar Site enquanto Client estiver inativo
    http_admin.post(reverse("core:site_reactivate", args=[new_site.pk]))
    new_site.refresh_from_db()
    assert new_site.is_active is False

    # Bloqueia reativar Asset enquanto Site/Client estiverem inativos
    http_admin.post(reverse("core:asset_reactivate", args=[new_asset.pk]))
    new_asset.refresh_from_db()
    assert new_asset.is_active is False

    # Reativando na ordem correta (Client -> Site -> Asset) funciona e restaura status ACTIVE
    http_admin.post(reverse("core:client_reactivate", args=[new_client.pk]))
    http_admin.post(reverse("core:site_reactivate", args=[new_site.pk]))
    http_admin.post(reverse("core:asset_reactivate", args=[new_asset.pk]))
    new_client.refresh_from_db()
    new_site.refresh_from_db()
    new_asset.refresh_from_db()
    assert new_client.is_active is True
    assert new_site.is_active is True
    assert new_asset.is_active is True
    assert new_asset.status == Asset.Status.ACTIVE
