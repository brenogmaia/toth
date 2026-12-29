from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.db import IntegrityError, transaction

from apps.core.models import Organization

from ..models import RecurrencePlan, WorkOrder
from .timezones import get_organization_localdate
from .work_orders import create_work_order


@dataclass(frozen=True)
class RecurrenceRunResult:
    checked: int
    due_candidates: int
    created: int
    skipped_existing: int

    def as_dict(self) -> dict[str, int]:
        return {
            "checked": self.checked,
            "due_candidates": self.due_candidates,
            "created": self.created,
            "skipped_existing": self.skipped_existing,
        }


def generate_due_work_orders(
    *,
    reference_date: date | None = None,
    organization: Organization | None = None,
) -> RecurrenceRunResult:
    """
    Percorre planos de recorrência com cadeia integralmente ativa e gera de forma idempotente
    uma WorkOrder (`origin='scheduled_recurrence'`) quando a data local da organização atingir
    `next_due_date - lead_time_days`.
    """
    plans_qs = (
        RecurrencePlan.objects.select_related(
            "organization",
            "asset",
            "asset__site",
            "asset__site__client",
            "checklist_template",
        )
        .filter(
            is_active=True,
            asset__is_active=True,
            asset__site__is_active=True,
            asset__site__client__is_active=True,
            organization__is_active=True,
        )
        .order_by("next_due_date", "created_at")
    )
    if organization is not None:
        plans_qs = plans_qs.filter(organization=organization)

    checked = 0
    due_candidates = 0
    created = 0
    skipped_existing = 0

    for plan in plans_qs:
        checked += 1
        org_today = reference_date or get_organization_localdate(plan.organization)
        if not plan.is_within_generation_window(reference_date=org_today):
            continue

        due_candidates += 1
        try:
            with transaction.atomic():
                locked_plan = (
                    RecurrencePlan.objects.select_for_update(of=("self",))
                    .select_related("organization", "asset", "checklist_template")
                    .get(pk=plan.pk)
                )
                if not locked_plan.is_active:
                    continue

                has_active_wo = WorkOrder.objects.filter(
                    recurrence_plan=locked_plan,
                    status__in=WorkOrder.ACTIVE_STATUSES,
                ).exists()
                if has_active_wo:
                    skipped_existing += 1
                    continue

                create_work_order(
                    organization=locked_plan.organization,
                    asset=locked_plan.asset,
                    origin=WorkOrder.Origin.SCHEDULED_RECURRENCE,
                    checklist_template=locked_plan.checklist_template,
                    recurrence_plan=locked_plan,
                    title=locked_plan.name,
                    scheduled_for=locked_plan.next_due_date,
                )
                created += 1
        except IntegrityError:
            # Fallback defensivo garantido pela UniqueConstraint parcial no PostgreSQL
            skipped_existing += 1

    return RecurrenceRunResult(
        checked=checked,
        due_candidates=due_candidates,
        created=created,
        skipped_existing=skipped_existing,
    )
