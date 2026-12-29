from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from apps.core.models import Asset, Organization

from ..models import RecurrencePlan, WorkOrder
from .timezones import get_organization_localdate, get_organization_zoneinfo


@dataclass(frozen=True)
class AssetComplianceSummary:
    status: str  # "up_to_date" | "due_soon" | "overdue" | "no_plan"
    label: str
    active_plans_count: int
    last_completed_at: datetime | None
    last_completed_local_str: str


@dataclass(frozen=True)
class OrganizationOperationalSummary:
    overdue_plans_count: int
    due_soon_plans_count: int
    up_to_date_plans_count: int
    open_work_orders_count: int
    in_progress_work_orders_count: int
    priority_plans: list[dict]
    recent_open_work_orders: list[WorkOrder]


def get_asset_compliance_summary(
    asset: Asset,
    *,
    reference_date: date | None = None,
) -> AssetComplianceSummary:
    """
    Calcula resumo de conformidade de lista branca para um ativo (usado no passaporte
    público e na ficha do ativo). Nunca expõe notas, fotos, assinaturas ou usuários.
    """
    org_today = reference_date or get_organization_localdate(asset.organization)
    active_plans = list(
        RecurrencePlan.objects.filter(
            organization_id=asset.organization_id,
            asset_id=asset.pk,
            is_active=True,
        ).only("id", "next_due_date", "lead_time_days", "organization_id")
    )

    last_completed_at = (
        WorkOrder.objects.filter(
            organization_id=asset.organization_id,
            asset_id=asset.pk,
            status=WorkOrder.Status.COMPLETED,
            completed_at__isnull=False,
        )
        .order_by("-completed_at")
        .values_list("completed_at", flat=True)
        .first()
    )

    last_completed_local_str = ""
    if last_completed_at is not None:
        tz = get_organization_zoneinfo(asset.organization)
        last_completed_local_str = last_completed_at.astimezone(tz).strftime("%d/%m/%Y às %H:%M")

    if not active_plans:
        return AssetComplianceSummary(
            status="no_plan",
            label="Sem plano/registro" if last_completed_at is None else "Sem plano ativo",
            active_plans_count=0,
            last_completed_at=last_completed_at,
            last_completed_local_str=last_completed_local_str,
        )

    statuses = set()
    for plan in active_plans:
        plan.organization = asset.organization
        statuses.add(plan.get_status(reference_date=org_today))

    if RecurrencePlan.ComplianceStatus.OVERDUE in statuses:
        status = RecurrencePlan.ComplianceStatus.OVERDUE
        label = RecurrencePlan.ComplianceStatus.OVERDUE.label
    elif RecurrencePlan.ComplianceStatus.DUE_SOON in statuses:
        status = RecurrencePlan.ComplianceStatus.DUE_SOON
        label = RecurrencePlan.ComplianceStatus.DUE_SOON.label
    else:
        status = RecurrencePlan.ComplianceStatus.UP_TO_DATE
        label = RecurrencePlan.ComplianceStatus.UP_TO_DATE.label

    return AssetComplianceSummary(
        status=status,
        label=label,
        active_plans_count=len(active_plans),
        last_completed_at=last_completed_at,
        last_completed_local_str=last_completed_local_str,
    )


def get_organization_operational_summary(
    organization: Organization,
    *,
    reference_date: date | None = None,
) -> OrganizationOperationalSummary:
    org_today = reference_date or get_organization_localdate(organization)
    active_plans = list(
        RecurrencePlan.objects.for_organization(organization)
        .select_related("asset", "asset__site", "asset__site__client", "checklist_template")
        .filter(
            is_active=True,
            asset__is_active=True,
            asset__site__is_active=True,
            asset__site__client__is_active=True,
        )
        .order_by("next_due_date", "name")
    )

    overdue_count = 0
    due_soon_count = 0
    up_to_date_count = 0
    priority_plans: list[dict] = []

    for plan in active_plans:
        plan.organization = organization
        status = plan.get_status(reference_date=org_today)
        if status == RecurrencePlan.ComplianceStatus.OVERDUE:
            overdue_count += 1
            priority_plans.append(
                {
                    "plan": plan,
                    "status": status,
                    "status_label": RecurrencePlan.ComplianceStatus.OVERDUE.label,
                }
            )
        elif status == RecurrencePlan.ComplianceStatus.DUE_SOON:
            due_soon_count += 1
            priority_plans.append(
                {
                    "plan": plan,
                    "status": status,
                    "status_label": RecurrencePlan.ComplianceStatus.DUE_SOON.label,
                }
            )
        else:
            up_to_date_count += 1

    open_count = (
        WorkOrder.objects.for_organization(organization)
        .filter(status=WorkOrder.Status.OPEN)
        .count()
    )
    in_progress_count = (
        WorkOrder.objects.for_organization(organization)
        .filter(status=WorkOrder.Status.IN_PROGRESS)
        .count()
    )
    recent_open = list(
        WorkOrder.objects.for_organization(organization)
        .select_related("asset", "asset__site", "asset__site__client", "assigned_to")
        .filter(status__in=WorkOrder.ACTIVE_STATUSES)
        .order_by("scheduled_for", "-created_at")[:6]
    )

    return OrganizationOperationalSummary(
        overdue_plans_count=overdue_count,
        due_soon_plans_count=due_soon_count,
        up_to_date_plans_count=up_to_date_count,
        open_work_orders_count=open_count,
        in_progress_work_orders_count=in_progress_count,
        priority_plans=priority_plans[:6],
        recent_open_work_orders=recent_open,
    )
