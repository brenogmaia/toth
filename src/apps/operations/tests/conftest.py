import base64
import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as DjangoTestClient
from PIL import Image, ImageDraw

from apps.core.models import Asset, Client, Membership, Organization, Site, User, UserPhone
from apps.operations.models import ChecklistItem, ChecklistTemplate


@pytest.fixture(autouse=True)
def isolated_media_root(settings, tmp_path):
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    settings.MEDIA_ROOT = media_dir
    return media_dir


@pytest.fixture
def org_a(db):
    return Organization.objects.create(
        name="Organização Alfa Ops",
        slug="org-alfa-ops",
        document="11.111.111/0001-11",
        timezone="America/Sao_Paulo",
    )


@pytest.fixture
def org_b(db):
    return Organization.objects.create(
        name="Organização Beta Ops",
        slug="org-beta-ops",
        document="22.222.222/0001-22",
        timezone="America/Sao_Paulo",
    )


@pytest.fixture
def admin_a(org_a):
    user = User.objects.create_user(
        full_name="Admin Alfa",
        email="admin.ops.alfa@example.com",
        password="Password123!",
    )
    membership = Membership.objects.create(
        user=user,
        organization=org_a,
        role=Membership.Role.ADMIN,
    )
    return user, membership


@pytest.fixture
def manager_a(org_a):
    user = User.objects.create_user(
        full_name="Gestor Alfa",
        email="gestor.ops.alfa@example.com",
        password="Password123!",
    )
    membership = Membership.objects.create(
        user=user,
        organization=org_a,
        role=Membership.Role.MANAGER,
    )
    return user, membership


@pytest.fixture
def tech_a(org_a):
    user = User.objects.create_user(
        full_name="Técnico Campo Alfa",
        email=None,
        password=None,
    )
    membership = Membership.objects.create(
        user=user,
        organization=org_a,
        role=Membership.Role.TECHNICIAN,
    )
    phone = UserPhone.objects.create(
        user=user,
        phone_e164="+5511977771111",
        label="Principal",
        is_primary=True,
        is_active=True,
    )
    return user, membership, phone


@pytest.fixture
def admin_b(org_b):
    user = User.objects.create_user(
        full_name="Admin Beta",
        email="admin.ops.beta@example.com",
        password="Password123!",
    )
    membership = Membership.objects.create(
        user=user,
        organization=org_b,
        role=Membership.Role.ADMIN,
    )
    return user, membership


@pytest.fixture
def auth_client_factory():
    def _make(user: User, organization: Organization) -> DjangoTestClient:
        http_client = DjangoTestClient()
        http_client.force_login(user)
        session = http_client.session
        session["organization_id"] = str(organization.pk)
        session.save()
        return http_client

    return _make


@pytest.fixture
def hierarchy_a(org_a):
    client_obj = Client.objects.create(
        organization=org_a,
        name="Cliente Alfa Ops",
        document="33.333.333/0001-33",
    )
    site_obj = Site.objects.create(
        organization=org_a,
        client=client_obj,
        name="Unidade Alfa Ops",
    )
    asset_obj = Asset.objects.create(
        organization=org_a,
        site=site_obj,
        name="Ativo Operacional Alfa 01",
        code="OPS-001",
        category="Infraestrutura",
    )
    return client_obj, site_obj, asset_obj


@pytest.fixture
def hierarchy_b(org_b):
    client_obj = Client.objects.create(
        organization=org_b,
        name="Cliente Beta Ops",
    )
    site_obj = Site.objects.create(
        organization=org_b,
        client=client_obj,
        name="Unidade Beta Ops",
    )
    asset_obj = Asset.objects.create(
        organization=org_b,
        site=site_obj,
        name="Ativo Operacional Beta 01",
        code="OPS-B01",
        category="Geral",
    )
    return client_obj, site_obj, asset_obj


@pytest.fixture
def sample_template_a(org_a):
    template = ChecklistTemplate.objects.create(
        organization=org_a,
        name="Checklist Padrão Alfa",
        description="Template completo com todos os tipos de itens.",
    )
    ChecklistItem.objects.create(
        template=template,
        order=1,
        label="Estado físico geral",
        item_type=ChecklistItem.ItemType.OK_NOK_NA,
        is_required=True,
        requires_photo=True,
    )
    ChecklistItem.objects.create(
        template=template,
        order=2,
        label="Sistema seguro para operação",
        item_type=ChecklistItem.ItemType.BOOLEAN,
        is_required=True,
        requires_photo=False,
    )
    ChecklistItem.objects.create(
        template=template,
        order=3,
        label="Leitura medida",
        item_type=ChecklistItem.ItemType.NUMBER,
        is_required=True,
        requires_photo=False,
    )
    ChecklistItem.objects.create(
        template=template,
        order=4,
        label="Observação livre",
        item_type=ChecklistItem.ItemType.TEXT,
        is_required=False,
        requires_photo=False,
    )
    return template


def make_test_jpeg_upload(
    *,
    width: int = 2400,
    height: int = 1800,
    orientation: int | None = 6,
    filename: str = "campo.jpg",
) -> SimpleUploadedFile:
    img = Image.new("RGB", (width, height), color=(40, 120, 200))
    draw = ImageDraw.Draw(img)
    draw.rectangle([50, 50, 400, 300], fill=(240, 200, 30))

    save_kwargs = {"format": "JPEG", "quality": 92}
    if orientation is not None:
        exif = img.getexif()
        exif[0x0112] = orientation  # Orientation tag
        exif[0x010F] = "CameraTeste"  # Make tag
        save_kwargs["exif"] = exif.tobytes()

    buffer = io.BytesIO()
    img.save(buffer, **save_kwargs)
    return SimpleUploadedFile(filename, buffer.getvalue(), content_type="image/jpeg")


def make_signature_data_url(*, blank: bool = False, variant: int = 1) -> str:
    img = Image.new("RGBA", (320, 120), (255, 255, 255, 0))
    if not blank:
        draw = ImageDraw.Draw(img)
        if variant == 1:
            draw.line([(20, 60), (140, 30), (280, 90)], fill=(15, 23, 42, 255), width=4)
        else:
            draw.line([(30, 100), (160, 20), (290, 40)], fill=(15, 23, 42, 255), width=6)
            draw.ellipse([120, 40, 200, 95], outline=(15, 23, 42, 255), width=4)
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"
