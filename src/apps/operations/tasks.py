from __future__ import annotations

import logging

from celery import shared_task

from .services.recurrence import generate_due_work_orders

logger = logging.getLogger(__name__)


@shared_task(name="apps.operations.tasks.generate_due_recurrence_work_orders")
def generate_due_recurrence_work_orders() -> dict[str, int]:
    """
    Task diária idempotente acionada pelo Celery Beat para gerar Ordens de Serviço
    de planos de recorrência dentro da janela de antecedência (`lead_time_days`).
    """
    result = generate_due_work_orders()
    summary = result.as_dict()
    logger.info(
        "Recorrência diária concluída: checked=%s due_candidates=%s created=%s skipped_existing=%s",
        summary["checked"],
        summary["due_candidates"],
        summary["created"],
        summary["skipped_existing"],
    )
    return summary
