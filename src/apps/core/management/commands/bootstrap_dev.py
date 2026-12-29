from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.models import Asset, Client, Membership, Organization, Site, User, UserPhone


class Command(BaseCommand):
    help = (
        "Popula de forma idempotente uma organização inicial e um usuário administrador "
        "para validação local em desenvolvimento."
    )

    def add_arguments(self, parser):
        parser.add_argument("--org-name", default="Garcia Maia Operações", help="Nome da organização")
        parser.add_argument("--org-slug", default="garcia-maia-ops", help="Slug único da organização")
        parser.add_argument("--email", default="admin@garciamaia.com.br", help="E-mail do admin inicial")
        parser.add_argument("--password", default="TothDev!2026", help="Senha do admin inicial")
        parser.add_argument("--full-name", default="Administrador Toth", help="Nome completo do admin")
        parser.add_argument(
            "--with-sample-data",
            action="store_true",
            help="Cria também um técnico sem e-mail, um cliente, uma unidade e um ativo de exemplo.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        org_name = options["org_name"]
        org_slug = options["org_slug"]
        email = options["email"].strip().lower()
        password = options["password"]
        full_name = options["full_name"]

        organization, org_created = Organization.objects.get_or_create(
            slug=org_slug,
            defaults={
                "name": org_name,
                "document": "00.000.000/0001-00",
                "timezone": "America/Sao_Paulo",
                "is_active": True,
            },
        )

        admin_user = User.objects.filter(email__iexact=email).first()
        user_created = False
        if admin_user is None:
            admin_user = User.objects.create_superuser(
                email=email,
                full_name=full_name,
                password=password,
            )
            user_created = True
        else:
            changed = False
            if not admin_user.is_active:
                admin_user.is_active = True
                changed = True
            if changed:
                admin_user.save(update_fields=["is_active", "updated_at"])

        membership, membership_created = Membership.objects.get_or_create(
            user=admin_user,
            organization=organization,
            defaults={
                "role": Membership.Role.ADMIN,
                "is_active": True,
            },
        )
        if not membership.is_active:
            membership.is_active = True
            membership.save(update_fields=["is_active", "updated_at"])

        self.stdout.write(
            self.style.SUCCESS(
                f"Organização: {organization.name} ({'criada' if org_created else 'existente'})"
            )
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Admin: {admin_user.email} ({'criado' if user_created else 'existente'}) "
                f"| Vínculo: {'criado' if membership_created else 'existente'}"
            )
        )

        if options["with_sample_data"]:
            self._ensure_sample_data(organization)

    def _ensure_sample_data(self, organization: Organization) -> None:
        sample_phone_e164 = "+5511999990001"
        existing_phone = UserPhone.objects.select_related("user").filter(
            phone_e164=sample_phone_e164
        ).first()
        if existing_phone is None:
            tech_user = User.objects.create_user(
                full_name="Técnico Campo Exemplo",
                email=None,
                password=None,
            )
            UserPhone.objects.create(
                user=tech_user,
                phone_e164=sample_phone_e164,
                label="Corporativo",
                is_primary=True,
                is_active=True,
            )
        else:
            tech_user = existing_phone.user

        Membership.objects.get_or_create(
            user=tech_user,
            organization=organization,
            defaults={
                "role": Membership.Role.TECHNICIAN,
                "is_active": True,
                "metadata": {"equipe": "Campo 01"},
            },
        )

        client, _ = Client.objects.get_or_create(
            organization=organization,
            name="Cliente Exemplo S.A.",
            defaults={
                "document": "11.222.333/0001-44",
                "contact_name": "Maria Souza",
                "contact_phone": "+5511988887777",
                "metadata": {"segmento": "Corporativo"},
            },
        )
        site, _ = Site.objects.get_or_create(
            organization=organization,
            client=client,
            name="Unidade Matriz",
            defaults={
                "address": "Av. Paulista, 1000",
                "city": "São Paulo",
                "state": "SP",
                "metadata": {"andar": "10º"},
            },
        )
        asset, _ = Asset.objects.get_or_create(
            organization=organization,
            site=site,
            code="AT-0001",
            defaults={
                "name": "Equipamento Central 01",
                "category": "Infraestrutura Geral",
                "status": Asset.Status.ACTIVE,
                "metadata": {"fabricante": "Genérico", "serie": "SN-001"},
            },
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"Dados de exemplo garantidos: Técnico ({sample_phone_e164}), "
                f"Cliente ({client.name}), Unidade ({site.name}), Ativo ({asset.name} -> {asset.public_url})"
            )
        )
