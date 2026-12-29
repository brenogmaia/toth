from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from apps.core.models import Organization
from apps.operations.services.recurrence import generate_due_work_orders


class Command(BaseCommand):
    help = (
        "Executa de forma idempotente a geração automática de Ordens de Serviço "
        "para planos de recorrência dentro da janela de antecedência (lead_time_days)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--org-slug",
            default="",
            help="Slug opcional para restringir a execução a uma organização específica.",
        )
        parser.add_argument(
            "--date",
            default="",
            help="Data de referência opcional no formato YYYY-MM-DD (sobrescreve a data local).",
        )

    def handle(self, *args, **options):
        organization = None
        org_slug = (options.get("org_slug") or "").strip()
        if org_slug:
            organization = Organization.objects.filter(slug=org_slug, is_active=True).first()
            if organization is None:
                raise CommandError(f"Organização ativa com slug '{org_slug}' não encontrada.")

        reference_date = None
        raw_date = (options.get("date") or "").strip()
        if raw_date:
            try:
                reference_date = date.fromisoformat(raw_date)
            except ValueError as exc:
                raise CommandError("Informe --date no formato YYYY-MM-DD.") from exc

        result = generate_due_work_orders(
            reference_date=reference_date,
            organization=organization,
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Recorrência executada: verificados={result.checked} | "
                f"elegíveis={result.due_candidates} | criadas={result.created} | "
                f"já existentes={result.skipped_existing}"
            )
        )
