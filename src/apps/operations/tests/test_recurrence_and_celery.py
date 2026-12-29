from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse

from apps.operations.models import RecurrencePlan, WorkOrder
from apps.operations.services.recurrence import generate_due_work_orders
from apps.operations.services.timezones import get_organization_localdate
from apps.operations.services.work_orders import complete_work_order
from apps.operations.tasks import generate_due_recurrence_work_orders


@pytest.mark.django_db
def test_multiple_active_plans_per_asset_and_lead_time_validation(
    org_a, org_b, hierarchy_a, hierarchy_b, sample_template_a
):
    _, _, asset_a = hierarchy_a
    _, _, asset_b = hierarchy_b
    today = date(2026, 6, 1)

    plan_30 = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Rotina 30 dias",
        interval_days=30,
        lead_time_days=7,
        next_due_date=today + timedelta(days=20),
    )
    plan_180 = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Revisão Semestral 180 dias",
        interval_days=180,
        lead_time_days=30,
        next_due_date=today + timedelta(days=150),
    )
    assert asset_a.recurrence_plans.filter(is_active=True).count() == 2
    assert plan_30.pk != plan_180.pk

    # lead_time_days >= interval_days deve ser rejeitado
    with pytest.raises(ValidationError):
        RecurrencePlan.objects.create(
            organization=org_a,
            asset=asset_a,
            checklist_template=sample_template_a,
            name="Plano Inválido",
            interval_days=7,
            lead_time_days=7,
            next_due_date=today + timedelta(days=7),
        )

    # Cross-tenant FK deve ser rejeitada no modelo
    with pytest.raises(ValidationError):
        RecurrencePlan.objects.create(
            organization=org_a,
            asset=asset_b,
            checklist_template=sample_template_a,
            name="Cross Tenant",
            interval_days=30,
            lead_time_days=7,
            next_due_date=today + timedelta(days=30),
        )


@pytest.mark.django_db
def test_recurrence_status_calculation_with_custom_lead_time_and_org_timezone(
    org_a, hierarchy_a, sample_template_a
):
    _, _, asset_a = hierarchy_a
    due = date(2026, 7, 30)

    plan = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Plano com antecedência 15d",
        interval_days=60,
        lead_time_days=15,
        next_due_date=due,
    )

    # 16 dias antes -> up_to_date
    assert plan.get_status(reference_date=date(2026, 7, 14)) == RecurrencePlan.ComplianceStatus.UP_TO_DATE
    # Exatamente 15 dias antes -> due_soon
    assert plan.get_status(reference_date=date(2026, 7, 15)) == RecurrencePlan.ComplianceStatus.DUE_SOON
    # No próprio dia -> due_soon
    assert plan.get_status(reference_date=date(2026, 7, 30)) == RecurrencePlan.ComplianceStatus.DUE_SOON
    # 1 dia depois -> overdue
    assert plan.get_status(reference_date=date(2026, 7, 31)) == RecurrencePlan.ComplianceStatus.OVERDUE

    # Verifica conversão de timezone da organização (UTC 01:30 do dia 15 -> ainda dia 14 em America/Sao_Paulo)
    utc_dt = datetime(2026, 7, 15, 1, 30, tzinfo=ZoneInfo("UTC"))
    assert get_organization_localdate(org_a, utc_dt) == date(2026, 7, 14)


@pytest.mark.django_db
def test_recurrence_task_and_command_idempotency_and_active_chain(
    org_a, hierarchy_a, sample_template_a, admin_a
):
    client_a, site_a, asset_a = hierarchy_a
    admin_user, _ = admin_a
    ref_today = date(2026, 8, 10)

    # Plano fora da janela (due em 20 dias, lead_time 7) -> não gera
    plan_future = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Futuro",
        interval_days=30,
        lead_time_days=7,
        next_due_date=ref_today + timedelta(days=20),
    )

    # Plano dentro da janela (due em 5 dias, lead_time 7) -> gera 1 OS
    plan_due = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Vencendo",
        interval_days=30,
        lead_time_days=7,
        next_due_date=ref_today + timedelta(days=5),
    )

    # 1ª execução gera apenas 1 OS
    res1 = generate_due_work_orders(reference_date=ref_today)
    assert res1.checked == 2
    assert res1.due_candidates == 1
    assert res1.created == 1
    assert res1.skipped_existing == 0

    wo = WorkOrder.objects.get(recurrence_plan=plan_due)
    assert wo.origin == WorkOrder.Origin.SCHEDULED_RECURRENCE
    assert wo.status == WorkOrder.Status.OPEN
    assert wo.scheduled_for == plan_due.next_due_date
    assert wo.items.count() == sample_template_a.items.count()
    assert not WorkOrder.objects.filter(recurrence_plan=plan_future).exists()

    # 2ª execução no mesmo dia é 100% idempotente
    res2 = generate_due_work_orders(reference_date=ref_today)
    assert res2.created == 0
    assert res2.skipped_existing == 1
    assert WorkOrder.objects.filter(recurrence_plan=plan_due).count() == 1

    # Mesmo após passar para in_progress, continua não duplicando
    wo.status = WorkOrder.Status.IN_PROGRESS
    wo.save()
    res3 = generate_due_work_orders(reference_date=ref_today)
    assert res3.created == 0
    assert res3.skipped_existing == 1

    # Task Celery e comando de gestão executam sem erro e mantêm idempotência
    call_command("generate_due_work_orders", "--date", ref_today.isoformat())
    assert WorkOrder.objects.filter(recurrence_plan=plan_due).count() == 1

    # Se o site for desativado, novo plano vencendo não gera OS (cadeia ativa)
    plan_inactive_chain = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Cadeia Inativa",
        interval_days=30,
        lead_time_days=10,
        next_due_date=ref_today + timedelta(days=2),
    )
    site_a.is_active = False
    site_a.save(update_fields=["is_active", "updated_at"])

    res_inactive = generate_due_work_orders(reference_date=ref_today)
    assert res_inactive.checked == 0
    assert not WorkOrder.objects.filter(recurrence_plan=plan_inactive_chain).exists()

    # Reativa site e valida task Celery direta
    site_a.is_active = True
    site_a.save(update_fields=["is_active", "updated_at"])
    plan_inactive_chain.next_due_date = get_organization_localdate(org_a) + timedelta(days=1)
    plan_inactive_chain.save(update_fields=["next_due_date", "updated_at"])

    task_result = generate_due_recurrence_work_orders()
    assert task_result["created"] >= 1
    task_result_again = generate_due_recurrence_work_orders()
    assert task_result_again["created"] == 0


@pytest.mark.django_db
def test_recurrence_manual_run_endpoint_for_manager(
    auth_client_factory, manager_a, org_a, hierarchy_a, sample_template_a
):
    manager_user, _ = manager_a
    _, _, asset_a = hierarchy_a
    http_manager = auth_client_factory(manager_user, org_a)

    org_today = get_organization_localdate(org_a)
    plan = RecurrencePlan.objects.create(
        organization=org_a,
        asset=asset_a,
        checklist_template=sample_template_a,
        name="Disparo Manual",
        interval_days=30,
        lead_time_days=7,
        next_due_date=org_today + timedelta(days=3),
    )

    resp1 = http_manager.post(reverse("operations:recurrence_run_now"))
    assert resp1.status_code == 302
    assert WorkOrder.objects.filter(recurrence_plan=plan).count() == 1

    resp2 = http_manager.post(reverse("operations:recurrence_run_now"))
    assert resp2.status_code == 302
    assert WorkOrder.objects.filter(recurrence_plan=plan).count() == 1
