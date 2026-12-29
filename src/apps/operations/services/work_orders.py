from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core.models import Asset, Membership, Organization, User

from ..models import (
    ChecklistItem,
    ChecklistTemplate,
    RecurrencePlan,
    WorkOrder,
    WorkOrderItem,
    WorkOrderPhoto,
)
from .media import decode_signature_data_url, process_uploaded_photo
from .timezones import get_organization_localdate


class WorkOrderLockedError(ValidationError):
    """Lançada quando há tentativa de mutar uma OS concluída ou cancelada."""


class WorkOrderCompletionError(ValidationError):
    """Lançada quando faltam itens ou fotos obrigatórias para concluir a OS."""


def _parse_optional_decimal(raw_value: str | Decimal | float | int | None, field_label: str) -> Decimal | None:
    if raw_value is None:
        return None
    if isinstance(raw_value, Decimal):
        return raw_value
    cleaned = str(raw_value).strip().replace(",", ".")
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValidationError(f"Valor numérico inválido para {field_label}.") from exc


@transaction.atomic
def create_work_order(
    *,
    organization: Organization,
    asset: Asset,
    origin: str = WorkOrder.Origin.MANUAL_BACKOFFICE,
    checklist_template: ChecklistTemplate | None = None,
    recurrence_plan: RecurrencePlan | None = None,
    assigned_to: User | None = None,
    title: str = "",
    scheduled_for: date | None = None,
    notes: str = "",
    metadata: dict | None = None,
    auto_start: bool = False,
) -> WorkOrder:
    """
    Cria uma Ordem de Serviço com snapshot imutável dos itens do ChecklistTemplate.
    Se `recurrence_plan` for informado sem template explícito, herda o template do plano.
    """
    effective_template = checklist_template
    if recurrence_plan is not None and effective_template is None:
        effective_template = recurrence_plan.checklist_template

    effective_title = (title or "").strip()
    if not effective_title:
        if recurrence_plan is not None:
            effective_title = recurrence_plan.name
        elif effective_template is not None:
            effective_title = effective_template.name
        else:
            effective_title = f"Atendimento — {asset.name}"

    effective_scheduled = scheduled_for
    if effective_scheduled is None and recurrence_plan is not None:
        effective_scheduled = recurrence_plan.next_due_date

    now = timezone.now()
    work_order = WorkOrder(
        organization=organization,
        asset=asset,
        checklist_template=effective_template,
        recurrence_plan=recurrence_plan,
        assigned_to=assigned_to,
        title=effective_title,
        status=WorkOrder.Status.IN_PROGRESS if auto_start else WorkOrder.Status.OPEN,
        origin=origin,
        scheduled_for=effective_scheduled,
        started_at=now if auto_start else None,
        notes=(notes or "").strip(),
        metadata=metadata or {},
    )
    work_order.save()

    if effective_template is not None:
        template_items = list(effective_template.items.order_by("order", "created_at"))
        snapshot_items = [
            WorkOrderItem(
                work_order=work_order,
                source_item_id=item.pk,
                order=item.order,
                label=item.label,
                item_type=item.item_type,
                is_required=item.is_required,
                requires_photo=item.requires_photo,
            )
            for item in template_items
        ]
        if snapshot_items:
            WorkOrderItem.objects.bulk_create(snapshot_items)

    return work_order


@transaction.atomic
def start_work_order(work_order: WorkOrder, user: User) -> WorkOrder:
    locked_wo = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
    if locked_wo.is_locked:
        raise WorkOrderLockedError("Esta ordem de serviço já foi encerrada e não pode ser iniciada.")

    if locked_wo.status == WorkOrder.Status.OPEN:
        locked_wo.status = WorkOrder.Status.IN_PROGRESS
        locked_wo.started_at = locked_wo.started_at or timezone.now()
        if locked_wo.assigned_to_id is None:
            has_membership = Membership.objects.filter(
                user_id=user.pk,
                organization_id=locked_wo.organization_id,
                is_active=True,
            ).exists()
            if has_membership:
                locked_wo.assigned_to = user
        locked_wo.save()
    return locked_wo


@transaction.atomic
def save_work_order_execution(
    *,
    work_order: WorkOrder,
    user: User,
    item_payloads: dict[str, dict],
    notes: str | None = None,
    latitude: str | Decimal | float | None = None,
    longitude: str | Decimal | float | None = None,
    geo_accuracy_m: str | Decimal | float | None = None,
) -> WorkOrder:
    """
    Salva respostas do checklist, observações e geolocalização opcional.
    Regra de GPS: nunca sobrescreve nem apaga coordenadas já salvas quando a requisição
    não traz coordenadas novas.
    """
    locked_wo = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
    if locked_wo.is_locked:
        raise WorkOrderLockedError("Esta ordem de serviço já está encerrada e não pode ser editada.")

    now = timezone.now()

    if locked_wo.status == WorkOrder.Status.OPEN:
        locked_wo.status = WorkOrder.Status.IN_PROGRESS
        locked_wo.started_at = locked_wo.started_at or now
        if locked_wo.assigned_to_id is None:
            has_membership = Membership.objects.filter(
                user_id=user.pk,
                organization_id=locked_wo.organization_id,
                is_active=True,
            ).exists()
            if has_membership:
                locked_wo.assigned_to = user

    if notes is not None:
        locked_wo.notes = notes.strip()

    # Geolocalização: atualiza somente se vierem coordenadas novas; valida faixas no servidor
    parsed_lat = _parse_optional_decimal(latitude, "latitude")
    parsed_lon = _parse_optional_decimal(longitude, "longitude")
    parsed_acc = _parse_optional_decimal(geo_accuracy_m, "precisão GPS")

    if parsed_lat is not None or parsed_lon is not None:
        if parsed_lat is None or parsed_lon is None:
            raise ValidationError("Informe latitude e longitude em conjunto.")
        if parsed_lat < Decimal("-90") or parsed_lat > Decimal("90"):
            raise ValidationError("Latitude fora do intervalo válido (-90 a 90).")
        if parsed_lon < Decimal("-180") or parsed_lon > Decimal("180"):
            raise ValidationError("Longitude fora do intervalo válido (-180 a 180).")
        if parsed_acc is not None and parsed_acc < Decimal("0"):
            raise ValidationError("Precisão de GPS não pode ser negativa.")

        locked_wo.latitude = parsed_lat.quantize(Decimal("0.000001"))
        locked_wo.longitude = parsed_lon.quantize(Decimal("0.000001"))
        locked_wo.geo_accuracy_m = (
            parsed_acc.quantize(Decimal("0.01")) if parsed_acc is not None else None
        )
        locked_wo.geo_captured_at = now

    locked_wo.save()

    items_by_id = {str(item.pk): item for item in locked_wo.items.all()}
    for item_id, payload in item_payloads.items():
        item = items_by_id.get(str(item_id))
        if item is None:
            continue

        raw_value = payload.get("value")
        observation = (payload.get("observation") or "").strip()
        item.observation = observation

        if item.item_type == ChecklistItem.ItemType.OK_NOK_NA:
            cleaned = (str(raw_value or "")).strip().lower()
            if cleaned in {
                WorkOrderItem.OkNokNa.OK,
                WorkOrderItem.OkNokNa.NOK,
                WorkOrderItem.OkNokNa.NA,
            }:
                item.status_value = cleaned
            elif cleaned == "":
                item.status_value = ""
            else:
                raise ValidationError(f"Resposta inválida para o item '{item.label}'.")

        elif item.item_type == ChecklistItem.ItemType.BOOLEAN:
            if raw_value in (True, "true", "True", "1", "yes", "sim"):
                item.boolean_value = True
            elif raw_value in (False, "false", "False", "0", "no", "nao", "não"):
                item.boolean_value = False
            elif raw_value in (None, ""):
                item.boolean_value = None
            else:
                raise ValidationError(f"Resposta booleana inválida para o item '{item.label}'.")

        elif item.item_type == ChecklistItem.ItemType.NUMBER:
            parsed_number = _parse_optional_decimal(raw_value, f"item '{item.label}'")
            item.number_value = parsed_number

        elif item.item_type == ChecklistItem.ItemType.TEXT:
            item.text_value = str(raw_value or "").strip()

        item.answered_at = now if item.is_answered() else None
        item.save()

    return locked_wo


@transaction.atomic
def save_work_order_signature(
    *,
    work_order: WorkOrder,
    user: User,
    signer_name: str,
    signer_document: str,
    signature_data_url: str,
) -> WorkOrder:
    locked_wo = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
    if locked_wo.is_locked:
        raise WorkOrderLockedError("Não é possível assinar uma ordem de serviço encerrada.")

    cleaned_name = (signer_name or "").strip()
    if not cleaned_name:
        raise ValidationError("Informe o nome do responsável local para salvar a assinatura.")

    png_file = decode_signature_data_url(signature_data_url)
    old_signature_name = locked_wo.signature_image.name if locked_wo.has_signature else None
    storage = locked_wo.signature_image.storage

    now = timezone.now()
    if locked_wo.status == WorkOrder.Status.OPEN:
        locked_wo.status = WorkOrder.Status.IN_PROGRESS
        locked_wo.started_at = locked_wo.started_at or now
        if locked_wo.assigned_to_id is None:
            has_membership = Membership.objects.filter(
                user_id=user.pk,
                organization_id=locked_wo.organization_id,
                is_active=True,
            ).exists()
            if has_membership:
                locked_wo.assigned_to = user

    locked_wo.signer_name = cleaned_name
    locked_wo.signer_document = (signer_document or "").strip()
    locked_wo.signature_image.save(png_file.name, png_file, save=False)
    locked_wo.signed_at = now
    locked_wo.save()

    if old_signature_name and old_signature_name != locked_wo.signature_image.name:
        transaction.on_commit(lambda name=old_signature_name: storage.delete(name))

    return locked_wo


@transaction.atomic
def add_work_order_photo(
    *,
    work_order: WorkOrder,
    uploaded_file,
    uploaded_by: User,
    work_order_item: WorkOrderItem | None = None,
    caption: str = "",
) -> WorkOrderPhoto:
    locked_wo = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
    if locked_wo.is_locked:
        raise WorkOrderLockedError(
            "Não é possível anexar fotos a uma ordem de serviço concluída ou cancelada."
        )

    if work_order_item is not None and work_order_item.work_order_id != locked_wo.pk:
        raise ValidationError("O item selecionado não pertence a esta ordem de serviço.")

    processed = process_uploaded_photo(uploaded_file)

    now = timezone.now()
    if locked_wo.status == WorkOrder.Status.OPEN:
        locked_wo.status = WorkOrder.Status.IN_PROGRESS
        locked_wo.started_at = locked_wo.started_at or now
        locked_wo.save()

    photo = WorkOrderPhoto(
        organization=locked_wo.organization,
        work_order=locked_wo,
        work_order_item=work_order_item,
        uploaded_by=uploaded_by,
        caption=(caption or "").strip(),
        file_size_bytes=processed.file_size_bytes,
        width=processed.width,
        height=processed.height,
    )
    photo.image.save(processed.content_file.name, processed.content_file, save=False)
    photo.save()
    return photo


@transaction.atomic
def delete_work_order_photo(photo: WorkOrderPhoto) -> None:
    locked_wo = WorkOrder.objects.select_for_update().get(pk=photo.work_order_id)
    if locked_wo.is_locked:
        raise WorkOrderLockedError(
            "Não é possível remover fotos de uma ordem de serviço concluída ou cancelada."
        )

    image_name = photo.image.name if photo.image else ""
    storage = photo.image.storage
    photo.delete()

    if image_name:
        transaction.on_commit(lambda name=image_name: storage.delete(name))


def get_completion_blockers(work_order: WorkOrder) -> list[str]:
    """Retorna a lista de pendências que impedem a conclusão da OS."""
    blockers: list[str] = []
    items = work_order.items.prefetch_related("photos").order_by("order", "created_at")
    for item in items:
        if item.is_required and not item.is_answered():
            blockers.append(f"Item obrigatório pendente: {item.order}. {item.label}")
        if item.requires_photo and not item.photos.exists():
            blockers.append(f"Foto obrigatória pendente no item: {item.order}. {item.label}")
    return blockers


@transaction.atomic
def complete_work_order(work_order: WorkOrder, user: User) -> WorkOrder:
    locked_wo = (
        WorkOrder.objects.select_for_update(of=("self",))
        .select_related("organization", "recurrence_plan")
        .get(pk=work_order.pk)
    )
    if locked_wo.is_locked:
        raise WorkOrderLockedError("Esta ordem de serviço já foi encerrada.")

    blockers = get_completion_blockers(locked_wo)
    if blockers:
        raise WorkOrderCompletionError(blockers)

    now = timezone.now()
    locked_wo.status = WorkOrder.Status.COMPLETED
    locked_wo.started_at = locked_wo.started_at or now
    locked_wo.completed_at = now
    locked_wo.completed_by = user
    locked_wo.save()

    if locked_wo.recurrence_plan_id:
        plan = RecurrencePlan.objects.select_for_update().get(pk=locked_wo.recurrence_plan_id)
        completion_local_date = get_organization_localdate(locked_wo.organization, now)
        plan.last_completed_at = now
        plan.next_due_date = completion_local_date + timedelta(days=plan.interval_days)
        plan.save(update_fields=["last_completed_at", "next_due_date", "updated_at"])

    return locked_wo


@transaction.atomic
def cancel_work_order(work_order: WorkOrder) -> WorkOrder:
    locked_wo = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
    if locked_wo.is_locked:
        raise WorkOrderLockedError("Esta ordem de serviço já foi encerrada e não pode ser cancelada.")

    locked_wo.status = WorkOrder.Status.CANCELED
    locked_wo.canceled_at = timezone.now()
    locked_wo.save()
    return locked_wo
