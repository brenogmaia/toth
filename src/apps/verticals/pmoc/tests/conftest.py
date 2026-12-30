import pytest
from django.test import Client as DjangoTestClient

from apps.core.models import Asset, Client, Membership, Organization, Site, User, UserPhone


@pytest.fixture(autouse=True)
def isolated_media_root(settings, tmp_path):
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    settings.MEDIA_ROOT = media_dir
    return media_dir


@pytest.fixture
def org_pmoc(db):
    return Organization.objects.create(
        name="ClimaTech PMOC",
        slug="climatech-pmoc",
        document="77.777.777/0001-77",
        settings={"enabled_verticals": ["pmoc"]},
    )


@pytest.fixture
def org_plain(db):
    return Organization.objects.create(
        name="Empresa Agnóstica",
        slug="empresa-agnostica",
        document="88.888.888/0001-88",
        settings={},
    )


@pytest.fixture
def admin_pmoc(org_pmoc):
    user = User.objects.create_user(
        full_name="Admin PMOC",
        email="admin.pmoc@example.com",
        password="Password123!",
    )
    membership = Membership.objects.create(
        user=user,
        organization=org_pmoc,
        role=Membership.Role.ADMIN,
    )
    return user, membership


@pytest.fixture
def manager_pmoc(org_pmoc):
    user = User.objects.create_user(
        full_name="Gestor PMOC",
        email="gestor.pmoc@example.com",
        password="Password123!",
    )
    membership = Membership.objects.create(
        user=user,
        organization=org_pmoc,
        role=Membership.Role.MANAGER,
    )
    return user, membership


@pytest.fixture
def tech_pmoc(org_pmoc):
    user = User.objects.create_user(
        full_name="Técnico PMOC",
        email=None,
        password=None,
    )
    membership = Membership.objects.create(
        user=user,
        organization=org_pmoc,
        role=Membership.Role.TECHNICIAN,
    )
    UserPhone.objects.create(
        user=user,
        phone_e164="+5511966661111",
        label="Principal",
        is_primary=True,
        is_active=True,
    )
    return user, membership


@pytest.fixture
def admin_plain(org_plain):
    user = User.objects.create_user(
        full_name="Admin Genérico",
        email="admin.plain@example.com",
        password="Password123!",
    )
    membership = Membership.objects.create(
        user=user,
        organization=org_plain,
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
def pmoc_hierarchy(org_pmoc):
    client_obj = Client.objects.create(organization=org_pmoc, name="Clínica Saúde Total")
    site_obj = Site.objects.create(
        organization=org_pmoc,
        client=client_obj,
        name="Unidade Jardins",
        city="São Paulo",
        state="SP",
    )
    asset_obj = Asset.objects.create(
        organization=org_pmoc,
        site=site_obj,
        name="Split Consultório 01",
        code="AC-001",
        category="Climatização",
        metadata={"legado_erp": "ERP-991", "pmoc": {"custom_field_ext": "preservar"}},
    )
    return client_obj, site_obj, asset_obj


@pytest.fixture
def plain_hierarchy(org_plain):
    client_obj = Client.objects.create(organization=org_plain, name="Indústria Geral")
    site_obj = Site.objects.create(organization=org_plain, client=client_obj, name="Planta 01")
    asset_obj = Asset.objects.create(
        organization=org_plain,
        site=site_obj,
        name="Gerador Principal",
        code="GER-01",
        category="Energia",
    )
    return client_obj, site_obj, asset_obj
