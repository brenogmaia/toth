import pytest
from django.test import Client as DjangoTestClient

from apps.core.models import Asset, Client, Membership, Organization, Site, User, UserPhone


@pytest.fixture
def org_a(db):
    return Organization.objects.create(
        name="Organização Alfa",
        slug="org-alfa",
        document="11.111.111/0001-11",
    )


@pytest.fixture
def org_b(db):
    return Organization.objects.create(
        name="Organização Beta",
        slug="org-beta",
        document="22.222.222/0001-22",
    )


@pytest.fixture
def admin_a(org_a):
    user = User.objects.create_user(
        full_name="Admin Alfa",
        email="admin.alfa@example.com",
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
        email="gestor.alfa@example.com",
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
        full_name="Técnico Alfa",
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
        phone_e164="+5511999991111",
        label="Principal",
        is_primary=True,
        is_active=True,
    )
    return user, membership, phone


@pytest.fixture
def admin_b(org_b):
    user = User.objects.create_user(
        full_name="Admin Beta",
        email="admin.beta@example.com",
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
def sample_hierarchy_a(org_a):
    client_obj = Client.objects.create(
        organization=org_a,
        name="Cliente Alfa",
        document="33.333.333/0001-33",
        contact_name="Contato Privado Alfa",
        contact_phone="+5511988881111",
        metadata={"segredo_cliente": "valor-confidencial-cli"},
    )
    site_obj = Site.objects.create(
        organization=org_a,
        client=client_obj,
        name="Unidade Centro Alfa",
        address="Rua Privada, 100",
        city="São Paulo",
        state="SP",
        metadata={"segredo_site": "valor-confidencial-site"},
    )
    asset_obj = Asset.objects.create(
        organization=org_a,
        site=site_obj,
        name="Equipamento Alfa 01",
        code="ALFA-001",
        category="Infraestrutura",
        status=Asset.Status.ACTIVE,
        metadata={"segredo_interno": "NAO-EXPOR-NO-PASSAPORTE"},
    )
    return client_obj, site_obj, asset_obj


@pytest.fixture
def sample_hierarchy_b(org_b):
    client_obj = Client.objects.create(
        organization=org_b,
        name="Cliente Beta",
        document="44.444.444/0001-44",
    )
    site_obj = Site.objects.create(
        organization=org_b,
        client=client_obj,
        name="Unidade Sul Beta",
    )
    asset_obj = Asset.objects.create(
        organization=org_b,
        site=site_obj,
        name="Equipamento Beta 01",
        code="BETA-001",
        category="Geral",
    )
    return client_obj, site_obj, asset_obj
