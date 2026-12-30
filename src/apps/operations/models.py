from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.core.models import (
    Asset,
    Membership,
    Organization,
    OrganizationScopedManager,
    TimestampedModel,
    User,
)
from apps.core.validators import validate_metadata_dict

from .services.timezones import get_organization_localdate


def work_order_photo_upload_to(instance: "WorkOrderPhoto", filename: str) -> str:
    ext = "webp"
    if "." in filename:
        candidate = filename.rsplit(".", 1)[-1].lower()
        if candidate in {"webp", "jpg", "jpeg", "png"}:
            ext = candidate
    return (
        f"orgs/{instance.organization_id}/work_orders/{instance.work_order_id}"
        f"/photos/{uuid.uuid4()}.{ext}"
    )


def work_order_signature_upload_to(instance: "WorkOrder", filename: str) -> str:
    return (
        f"orgs/{instance.organization_id}/work_orders/{instance.pk}"
        f"/signatures/{uuid.uuid4()}.png"
    )


class ChecklistTemplate(TimestampedModel):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="checklist_templates",
        verbose_name="Organização",
    )
    name = models.CharField("Nome do template", max_length=255)
    description = models.TextField("Descrição", blank=True, default="")
    is_active = models.BooleanField("Ativo", default=True)
    metadata = models.JSONField(
        "Metadados",
        default=dict,
        blank=True,
        validators=[validate_metadata_dict],
    )

    objects = OrganizationScopedManager()

    class Meta:
        verbose_name = "Template de Checklist"
        verbose_name_plural = "Templates de Checklist"
        ordering = ["-is_active", "name"]
        indexes = [
            models.Index(fields=["organization", "is_active", "name"]),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def has_historical_usage(self) -> bool:
        return self.recurrence_plans.exists() or self.work_orders.exists()


class ChecklistItem(TimestampedModel):
    class ItemType(models.TextChoices):
        OK_NOK_NA = "ok_nok_na", "OK / NOK / N/A"
        BOOLEAN = "boolean", "Sim / Não"
        TEXT = "text", "Texto"
        NUMBER = "number", "Número"

    template = models.ForeignKey(
        ChecklistTemplate,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="Template",
    )
    order = models.PositiveIntegerField("Ordem", default=1)
    label = models.CharField("Descrição do item", max_length=255)
    item_type = models.CharField(
        "Tipo de resposta",
        max_length=20,
        choices=ItemType.choices,
        default=ItemType.OK_NOK_NA,
    )
    is_required = models.BooleanField("Obrigatório", default=True)
    requires_photo = models.BooleanField("Exige foto", default=False)

    class Meta:
        verbose_name = "Item de Checklist"
        verbose_name_plural = "Itens de Checklist"
        ordering = ["order", "created_at"]

    def __str__(self) -> str:
        return f"{self.order}. {self.label}"


class RecurrencePlan(TimestampedModel):
    class ComplianceStatus(models.TextChoices):
        UP_TO_DATE = "up_to_date", "Em dia"
        DUE_SOON = "due_soon", "Vencendo"
        OVERDUE = "overdue", "Vencido"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="recurrence_plans",
        verbose_name="Organização",
    )
    asset = models.ForeignKey(
        Asset,
        on_delete=models.CASCADE,
        related_name="recurrence_plans",
        verbose_name="Ativo",
    )
    checklist_template = models.ForeignKey(
        ChecklistTemplate,
        on_delete=models.PROTECT,
        related_name="recurrence_plans",
        verbose_name="Template de checklist",
    )
    name = models.CharField("Nome do plano", max_length=255)
    interval_days = models.PositiveIntegerField(
        "Intervalo (dias)",
        validators=[MinValueValidator(1)],
    )
    lead_time_days = models.PositiveIntegerField(
        "Antecedência (dias)",
        default=7,
    )
    next_due_date = models.DateField("Próximo vencimento", db_index=True)
    last_completed_at = models.DateTimeField("Última conclusão", null=True, blank=True)
    is_active = models.BooleanField("Ativo", default=True)
    metadata = models.JSONField(
        "Metadados",
        default=dict,
        blank=True,
        validators=[validate_metadata_dict],
    )

    objects = OrganizationScopedManager()

    class Meta:
        verbose_name = "Plano de Recorrência"
        verbose_name_plural = "Planos de Recorrência"
        ordering = ["-is_active", "next_due_date", "name"]
        indexes = [
            models.Index(fields=["organization", "is_active", "next_due_date"]),
            models.Index(fields=["asset", "is_active"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} — {self.asset.name}"

    def clean(self) -> None:
        super().clean()
        errors = {}

        if self.interval_days is not None and self.interval_days < 1:
            errors["interval_days"] = "O intervalo deve ser de pelo menos 1 dia."

        if (
            self.interval_days is not None
            and self.lead_time_days is not None
            and self.lead_time_days >= self.interval_days
        ):
            errors["lead_time_days"] = (
                "A antecedência (dias) deve ser estritamente menor que o intervalo do plano."
            )

        if self.asset_id and self.organization_id:
            if self.asset.organization_id != self.organization_id:
                errors["asset"] = "O ativo deve pertencer à mesma organização do plano."

        if self.checklist_template_id and self.organization_id:
            if self.checklist_template.organization_id != self.organization_id:
                errors["checklist_template"] = (
                    "O template de checklist deve pertencer à mesma organização do plano."
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    @property
    def lead_window_start_date(self) -> date:
        return self.next_due_date - timedelta(days=self.lead_time_days)

    def get_status(self, reference_date: date | None = None) -> str:
        today = reference_date or get_organization_localdate(self.organization)
        if today > self.next_due_date:
            return self.ComplianceStatus.OVERDUE
        if today >= self.lead_window_start_date:
            return self.ComplianceStatus.DUE_SOON
        return self.ComplianceStatus.UP_TO_DATE

    def get_status_label(self, reference_date: date | None = None) -> str:
        status = self.get_status(reference_date=reference_date)
        return self.ComplianceStatus(status).label

    def is_within_generation_window(self, reference_date: date | None = None) -> bool:
        today = reference_date or get_organization_localdate(self.organization)
        return today >= self.lead_window_start_date


class WorkOrder(TimestampedModel):
    class Status(models.TextChoices):
        OPEN = "open", "Aberta"
        IN_PROGRESS = "in_progress", "Em andamento"
        COMPLETED = "completed", "Concluída"
        CANCELED = "canceled", "Cancelada"

    class Origin(models.TextChoices):
        SCANNED_QR = "scanned_qr", "QR Code em Campo"
        MANUAL_BACKOFFICE = "manual_backoffice", "Manual (Gestão)"
        SCHEDULED_RECURRENCE = "scheduled_recurrence", "Recorrência Automática"

    LOCKED_STATUSES = {Status.COMPLETED, Status.CANCELED}
    ACTIVE_STATUSES = {Status.OPEN, Status.IN_PROGRESS}

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="work_orders",
        verbose_name="Organização",
    )
    asset = models.ForeignKey(
        Asset,
        on_delete=models.CASCADE,
        related_name="work_orders",
        verbose_name="Ativo",
    )
    checklist_template = models.ForeignKey(
        ChecklistTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="work_orders",
        verbose_name="Template de origem",
    )
    recurrence_plan = models.ForeignKey(
        RecurrencePlan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="work_orders",
        verbose_name="Plano de recorrência",
    )
    assigned_to = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_work_orders",
        verbose_name="Responsável atribuído",
    )
    completed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="completed_work_orders",
        verbose_name="Concluída por",
    )
    title = models.CharField("Título", max_length=255, blank=True, default="")
    status = models.CharField(
        "Status",
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
        db_index=True,
    )
    origin = models.CharField(
        "Origem",
        max_length=30,
        choices=Origin.choices,
        default=Origin.MANUAL_BACKOFFICE,
    )
    scheduled_for = models.DateField("Agendada para", null=True, blank=True)
    started_at = models.DateTimeField("Iniciada em", null=True, blank=True)
    completed_at = models.DateTimeField("Concluída em", null=True, blank=True, db_index=True)
    canceled_at = models.DateTimeField("Cancelada em", null=True, blank=True)
    notes = models.TextField("Observações técnicas", blank=True, default="")

    # Geolocalização opcional
    latitude = models.DecimalField(
        "Latitude", max_digits=9, decimal_places=6, null=True, blank=True
    )
    longitude = models.DecimalField(
        "Longitude", max_digits=9, decimal_places=6, null=True, blank=True
    )
    geo_accuracy_m = models.DecimalField(
        "Precisão GPS (m)", max_digits=8, decimal_places=2, null=True, blank=True
    )
    geo_captured_at = models.DateTimeField("GPS capturado em", null=True, blank=True)

    # Assinatura digital do responsável local
    signer_name = models.CharField("Nome do responsável local", max_length=255, blank=True, default="")
    signer_document = models.CharField(
        "Documento do responsável", max_length=32, blank=True, default=""
    )
    signature_image = models.ImageField(
        "Assinatura digital",
        upload_to=work_order_signature_upload_to,
        max_length=255,
        null=True,
        blank=True,
    )
    signed_at = models.DateTimeField("Assinada em", null=True, blank=True)

    metadata = models.JSONField(
        "Metadados",
        default=dict,
        blank=True,
        validators=[validate_metadata_dict],
    )

    objects = OrganizationScopedManager()

    class Meta:
        verbose_name = "Ordem de Serviço"
        verbose_name_plural = "Ordens de Serviço"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "status", "-created_at"]),
            models.Index(fields=["asset", "status", "-completed_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["recurrence_plan"],
                condition=Q(recurrence_plan__isnull=False, status__in=["open", "in_progress"]),
                name="uniq_ops_active_wo_per_recurrence_plan",
            ),
        ]

    def __str__(self) -> str:
        label = self.title or "Ordem de Serviço"
        return f"{label} — {self.asset.name} ({self.get_status_display()})"

    @property
    def is_locked(self) -> bool:
        return self.status in self.LOCKED_STATUSES

    @property
    def has_geolocation(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    @property
    def has_signature(self) -> bool:
        return bool(self.signature_image and self.signature_image.name)

    def _get_persisted_state(self) -> dict | None:
        if self._state.adding:
            return None
        return (
            WorkOrder.objects.filter(pk=self.pk)
            .values("status", "assigned_to_id")
            .first()
        )

    def clean(self) -> None:
        super().clean()
        errors = {}

        persisted = self._get_persisted_state()
        if persisted is not None and persisted["status"] in self.LOCKED_STATUSES:
            raise ValidationError(
                "Ordens de serviço concluídas ou canceladas são imutáveis e não podem ser alteradas."
            )

        if self.asset_id and self.organization_id:
            if self.asset.organization_id != self.organization_id:
                errors["asset"] = "O ativo deve pertencer à mesma organização da ordem de serviço."

        if self.checklist_template_id and self.organization_id:
            if self.checklist_template.organization_id != self.organization_id:
                errors["checklist_template"] = (
                    "O template de checklist deve pertencer à mesma organização."
                )

        if self.recurrence_plan_id and self.organization_id:
            if self.recurrence_plan.organization_id != self.organization_id:
                errors["recurrence_plan"] = (
                    "O plano de recorrência deve pertencer à mesma organização."
                )
            elif self.asset_id and self.recurrence_plan.asset_id != self.asset_id:
                errors["recurrence_plan"] = (
                    "O plano de recorrência deve estar vinculado ao mesmo ativo da OS."
                )

        # Valida Membership ativa para assigned_to apenas na criação ou troca de técnico,
        # para não bloquear conclusão/cancelamento caso o técnico seja desativado depois.
        if self.assigned_to_id and self.organization_id:
            assignment_changed = (
                persisted is None or persisted["assigned_to_id"] != self.assigned_to_id
            )
            if assignment_changed:
                has_active_membership = Membership.objects.filter(
                    user_id=self.assigned_to_id,
                    organization_id=self.organization_id,
                    is_active=True,
                ).exists()
                if not has_active_membership:
                    errors["assigned_to"] = (
                        "O usuário atribuído precisa possuir vínculo ativo nesta organização."
                    )

        # Validação de faixas de geolocalização
        if (self.latitude is None) != (self.longitude is None):
            errors["latitude"] = "Latitude e longitude devem ser informadas em conjunto."
        elif self.latitude is not None and self.longitude is not None:
            if self.latitude < Decimal("-90") or self.latitude > Decimal("90"):
                errors["latitude"] = "A latitude deve estar entre -90 e 90."
            if self.longitude < Decimal("-180") or self.longitude > Decimal("180"):
                errors["longitude"] = "A longitude deve estar entre -180 e 180."

        if self.geo_accuracy_m is not None and self.geo_accuracy_m < Decimal("0"):
            errors["geo_accuracy_m"] = "A precisão de GPS não pode ser negativa."

        if self.has_signature and not (self.signer_name or "").strip():
            errors["signer_name"] = (
                "O nome do responsável local é obrigatório ao registrar assinatura."
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            persisted_status = (
                WorkOrder.objects.filter(pk=self.pk)
                .values_list("status", flat=True)
                .first()
            )
            if persisted_status in self.LOCKED_STATUSES:
                raise ValidationError(
                    "Ordens de serviço concluídas ou canceladas são imutáveis e não podem ser alteradas."
                )
        self.clean()
        super().save(*args, **kwargs)


class WorkOrderItem(TimestampedModel):
    class OkNokNa(models.TextChoices):
        OK = "ok", "OK"
        NOK = "nok", "NOK"
        NA = "na", "N/A"

    work_order = models.ForeignKey(
        WorkOrder,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="Ordem de Serviço",
    )
    # Referência solta (sem FK) para manter o snapshot 100% desacoplado do template
    source_item_id = models.UUIDField("ID do item de origem", null=True, blank=True)
    order = models.PositiveIntegerField("Ordem", default=1)
    label = models.CharField("Descrição do item", max_length=255)
    item_type = models.CharField(
        "Tipo de resposta",
        max_length=20,
        choices=ChecklistItem.ItemType.choices,
        default=ChecklistItem.ItemType.OK_NOK_NA,
    )
    is_required = models.BooleanField("Obrigatório", default=True)
    requires_photo = models.BooleanField("Exige foto", default=False)

    # Respostas da execução em campo
    status_value = models.CharField(
        "Resultado (OK/NOK/N/A)",
        max_length=10,
        choices=OkNokNa.choices,
        blank=True,
        default="",
    )
    boolean_value = models.BooleanField("Resultado (Sim/Não)", null=True, blank=True)
    text_value = models.TextField("Resposta textual", blank=True, default="")
    number_value = models.DecimalField(
        "Resposta numérica",
        max_digits=14,
        decimal_places=4,
        null=True,
        blank=True,
    )
    observation = models.TextField("Observação", blank=True, default="")
    answered_at = models.DateTimeField("Respondido em", null=True, blank=True)

    class Meta:
        verbose_name = "Item da Ordem de Serviço"
        verbose_name_plural = "Itens da Ordem de Serviço"
        ordering = ["order", "created_at"]

    def __str__(self) -> str:
        return f"{self.order}. {self.label}"

    def _assert_work_order_editable(self) -> None:
        if not self.work_order_id:
            return
        persisted_status = (
            WorkOrder.objects.filter(pk=self.work_order_id)
            .values_list("status", flat=True)
            .first()
        )
        if persisted_status in WorkOrder.LOCKED_STATUSES:
            raise ValidationError(
                "Não é possível alterar itens de uma ordem de serviço concluída ou cancelada."
            )

    def save(self, *args, **kwargs):
        self._assert_work_order_editable()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._assert_work_order_editable()
        return super().delete(*args, **kwargs)

    def is_answered(self) -> bool:
        if self.item_type == ChecklistItem.ItemType.OK_NOK_NA:
            return self.status_value in {
                self.OkNokNa.OK,
                self.OkNokNa.NOK,
                self.OkNokNa.NA,
            }
        if self.item_type == ChecklistItem.ItemType.BOOLEAN:
            return self.boolean_value is not None
        if self.item_type == ChecklistItem.ItemType.NUMBER:
            return self.number_value is not None
        if self.item_type == ChecklistItem.ItemType.TEXT:
            return bool((self.text_value or "").strip())
        return False

    def has_required_photo(self) -> bool:
        if not self.requires_photo:
            return True
        return self.photos.exists()

    @property
    def number_input_value(self) -> str:
        """Retorna number_value com ponto decimal (sem L10N) e sem zeros supérfluos."""
        if self.number_value is None:
            return ""
        text = format(self.number_value.normalize(), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return "0" if text in {"", "-0"} else text

    def display_answer(self) -> str:
        if self.item_type == ChecklistItem.ItemType.OK_NOK_NA:
            return self.get_status_value_display() if self.status_value else "—"
        if self.item_type == ChecklistItem.ItemType.BOOLEAN:
            if self.boolean_value is None:
                return "—"
            return "Sim" if self.boolean_value else "Não"
        if self.item_type == ChecklistItem.ItemType.NUMBER:
            return self.number_input_value or "—"
        if self.item_type == ChecklistItem.ItemType.TEXT:
            return (self.text_value or "").strip() or "—"
        return "—"


class WorkOrderPhoto(TimestampedModel):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="work_order_photos",
        verbose_name="Organização",
    )
    work_order = models.ForeignKey(
        WorkOrder,
        on_delete=models.CASCADE,
        related_name="photos",
        verbose_name="Ordem de Serviço",
    )
    work_order_item = models.ForeignKey(
        WorkOrderItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="photos",
        verbose_name="Item da OS",
    )
    uploaded_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_work_order_photos",
        verbose_name="Enviada por",
    )
    image = models.ImageField(
        "Imagem",
        upload_to=work_order_photo_upload_to,
        max_length=255,
    )
    caption = models.CharField("Legenda", max_length=255, blank=True, default="")
    file_size_bytes = models.PositiveIntegerField("Tamanho (bytes)", default=0)
    width = models.PositiveIntegerField("Largura (px)", default=0)
    height = models.PositiveIntegerField("Altura (px)", default=0)

    objects = OrganizationScopedManager()

    class Meta:
        verbose_name = "Foto de Evidência"
        verbose_name_plural = "Fotos de Evidência"
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["organization", "work_order"]),
        ]

    def __str__(self) -> str:
        return f"Foto {self.pk} — OS {self.work_order_id}"

    def _assert_work_order_editable(self) -> None:
        if not self.work_order_id:
            return
        persisted_status = (
            WorkOrder.objects.filter(pk=self.work_order_id)
            .values_list("status", flat=True)
            .first()
        )
        if persisted_status in WorkOrder.LOCKED_STATUSES:
            raise ValidationError(
                "Não é possível adicionar ou remover fotos em uma ordem de serviço concluída ou cancelada."
            )

    def clean(self) -> None:
        super().clean()
        errors = {}
        if self.work_order_id and self.organization_id:
            if self.work_order.organization_id != self.organization_id:
                errors["work_order"] = (
                    "A foto deve pertencer à mesma organização da ordem de serviço."
                )
        if self.work_order_item_id and self.work_order_id:
            if self.work_order_item.work_order_id != self.work_order_id:
                errors["work_order_item"] = (
                    "O item selecionado não pertence à ordem de serviço informada."
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self._assert_work_order_editable()
        self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._assert_work_order_editable()
        return super().delete(*args, **kwargs)
