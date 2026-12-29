from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError
from django.forms import inlineformset_factory

from apps.core.forms import CHECKBOX_CLASS, INPUT_CLASS, JSONMetadataField
from apps.core.models import Asset, Membership, Organization, User

from .models import ChecklistItem, ChecklistTemplate, RecurrencePlan, WorkOrder


class ChecklistTemplateForm(forms.ModelForm):
    metadata = JSONMetadataField(label="Metadados (JSONB)")

    class Meta:
        model = ChecklistTemplate
        fields = ["name", "description", "is_active", "metadata"]
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": INPUT_CLASS,
                    "placeholder": "Ex.: Inspeção Preventiva Mensal",
                }
            ),
            "description": forms.Textarea(
                attrs={
                    "class": INPUT_CLASS,
                    "rows": 3,
                    "placeholder": "Objetivo e orientações gerais para a equipe de campo",
                }
            ),
            "is_active": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
        }


class ChecklistItemForm(forms.ModelForm):
    class Meta:
        model = ChecklistItem
        fields = ["order", "label", "item_type", "is_required", "requires_photo"]
        widgets = {
            "order": forms.NumberInput(
                attrs={"class": INPUT_CLASS, "min": 1, "style": "max-width: 90px;"}
            ),
            "label": forms.TextInput(
                attrs={
                    "class": INPUT_CLASS,
                    "placeholder": "Ex.: Verificar integridade visual e limpeza geral",
                }
            ),
            "item_type": forms.Select(attrs={"class": INPUT_CLASS}),
            "is_required": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
            "requires_photo": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
        }


ChecklistItemFormSet = inlineformset_factory(
    ChecklistTemplate,
    ChecklistItem,
    form=ChecklistItemForm,
    extra=1,
    can_delete=True,
    min_num=0,
    validate_min=False,
)


class RecurrencePlanForm(forms.ModelForm):
    metadata = JSONMetadataField(label="Metadados (JSONB)")

    class Meta:
        model = RecurrencePlan
        fields = [
            "name",
            "asset",
            "checklist_template",
            "interval_days",
            "lead_time_days",
            "next_due_date",
            "is_active",
            "metadata",
        ]
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": INPUT_CLASS,
                    "placeholder": "Ex.: Inspeção de rotina (30 dias)",
                }
            ),
            "asset": forms.Select(attrs={"class": INPUT_CLASS}),
            "checklist_template": forms.Select(attrs={"class": INPUT_CLASS}),
            "interval_days": forms.NumberInput(
                attrs={"class": INPUT_CLASS, "min": 1, "placeholder": "30"}
            ),
            "lead_time_days": forms.NumberInput(
                attrs={"class": INPUT_CLASS, "min": 0, "placeholder": "7"}
            ),
            "next_due_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"class": INPUT_CLASS, "type": "date"},
            ),
            "is_active": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
        }

    def __init__(self, *args, organization: Organization, **kwargs):
        self.organization = organization
        super().__init__(*args, **kwargs)

        assets_qs = (
            Asset.objects.for_organization(organization)
            .select_related("site", "site__client")
            .filter(
                is_active=True,
                site__is_active=True,
                site__client__is_active=True,
            )
            .order_by("site__client__name", "site__name", "name")
        )
        if self.instance and self.instance.pk and self.instance.asset_id:
            assets_qs = (
                Asset.objects.for_organization(organization)
                .select_related("site", "site__client")
                .filter(pk=self.instance.asset_id)
                | assets_qs
            ).distinct()
        self.fields["asset"].queryset = assets_qs

        templates_qs = ChecklistTemplate.objects.for_organization(organization).filter(
            is_active=True
        )
        if self.instance and self.instance.pk and self.instance.checklist_template_id:
            templates_qs = (
                ChecklistTemplate.objects.for_organization(organization).filter(
                    pk=self.instance.checklist_template_id
                )
                | templates_qs
            ).distinct()
        self.fields["checklist_template"].queryset = templates_qs.order_by("name")

    def clean(self):
        cleaned_data = super().clean()
        asset = cleaned_data.get("asset")
        template = cleaned_data.get("checklist_template")
        interval_days = cleaned_data.get("interval_days")
        lead_time_days = cleaned_data.get("lead_time_days")

        if asset is not None and asset.organization_id != self.organization.pk:
            self.add_error("asset", "O ativo selecionado não pertence à sua organização.")
        if template is not None and template.organization_id != self.organization.pk:
            self.add_error(
                "checklist_template",
                "O template selecionado não pertence à sua organização.",
            )
        if (
            interval_days is not None
            and lead_time_days is not None
            and lead_time_days >= interval_days
        ):
            self.add_error(
                "lead_time_days",
                "A antecedência (dias) deve ser estritamente menor que o intervalo do plano.",
            )
        return cleaned_data


class WorkOrderCreateForm(forms.Form):
    asset = forms.ModelChoiceField(
        label="Ativo",
        queryset=Asset.objects.none(),
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    recurrence_plan = forms.ModelChoiceField(
        label="Plano de recorrência (opcional)",
        queryset=RecurrencePlan.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    checklist_template = forms.ModelChoiceField(
        label="Template de checklist (opcional se escolher um plano)",
        queryset=ChecklistTemplate.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    title = forms.CharField(
        label="Título (opcional — herda do template/plano se vazio)",
        max_length=255,
        required=False,
        widget=forms.TextInput(
            attrs={"class": INPUT_CLASS, "placeholder": "Ex.: Manutenção preventiva"}
        ),
    )
    assigned_to = forms.ModelChoiceField(
        label="Atribuir a (opcional)",
        queryset=User.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    scheduled_for = forms.DateField(
        label="Data prevista (opcional)",
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"class": INPUT_CLASS, "type": "date"}),
    )
    notes = forms.CharField(
        label="Observações iniciais (opcional)",
        required=False,
        widget=forms.Textarea(
            attrs={"class": INPUT_CLASS, "rows": 3, "placeholder": "Instruções para o técnico"}
        ),
    )

    def __init__(self, *args, organization: Organization, **kwargs):
        self.organization = organization
        super().__init__(*args, **kwargs)

        self.fields["asset"].queryset = (
            Asset.objects.for_organization(organization)
            .select_related("site", "site__client")
            .filter(
                is_active=True,
                site__is_active=True,
                site__client__is_active=True,
            )
            .order_by("site__client__name", "site__name", "name")
        )
        self.fields["checklist_template"].queryset = (
            ChecklistTemplate.objects.for_organization(organization)
            .filter(is_active=True)
            .order_by("name")
        )
        self.fields["recurrence_plan"].queryset = (
            RecurrencePlan.objects.for_organization(organization)
            .select_related("asset", "checklist_template")
            .filter(is_active=True)
            .order_by("next_due_date", "name")
        )
        active_member_ids = Membership.objects.for_organization(organization).filter(
            is_active=True,
            user__is_active=True,
        ).values_list("user_id", flat=True)
        self.fields["assigned_to"].queryset = User.objects.filter(
            pk__in=active_member_ids
        ).order_by("full_name")

    def clean(self):
        cleaned_data = super().clean()
        asset = cleaned_data.get("asset")
        plan = cleaned_data.get("recurrence_plan")
        template = cleaned_data.get("checklist_template")

        if plan is not None:
            if asset is not None and plan.asset_id != asset.pk:
                self.add_error(
                    "recurrence_plan",
                    "O plano selecionado pertence a outro ativo.",
                )
            if WorkOrder.objects.filter(
                recurrence_plan=plan,
                status__in=WorkOrder.ACTIVE_STATUSES,
            ).exists():
                self.add_error(
                    "recurrence_plan",
                    "Já existe uma OS aberta ou em andamento vinculada a este plano.",
                )
            if template is None:
                cleaned_data["checklist_template"] = plan.checklist_template

        return cleaned_data


class QuickQRWorkOrderForm(forms.Form):
    recurrence_plan = forms.ModelChoiceField(
        label="Plano de recorrência (preventiva adiantada/programada)",
        queryset=RecurrencePlan.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    checklist_template = forms.ModelChoiceField(
        label="Ou selecione um checklist avulso",
        queryset=ChecklistTemplate.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    title = forms.CharField(
        label="Título do atendimento (opcional)",
        max_length=255,
        required=False,
        widget=forms.TextInput(
            attrs={"class": INPUT_CLASS, "placeholder": "Ex.: Atendimento corretivo em campo"}
        ),
    )

    def __init__(self, *args, organization: Organization, asset: Asset, **kwargs):
        self.organization = organization
        self.asset = asset
        super().__init__(*args, **kwargs)

        busy_plan_ids = WorkOrder.objects.for_organization(organization).filter(
            recurrence_plan__isnull=False,
            status__in=WorkOrder.ACTIVE_STATUSES,
        ).values_list("recurrence_plan_id", flat=True)

        self.fields["recurrence_plan"].queryset = (
            RecurrencePlan.objects.for_organization(organization)
            .select_related("checklist_template")
            .filter(asset=asset, is_active=True)
            .exclude(pk__in=busy_plan_ids)
            .order_by("next_due_date", "name")
        )
        self.fields["checklist_template"].queryset = (
            ChecklistTemplate.objects.for_organization(organization)
            .filter(is_active=True)
            .order_by("name")
        )

    def clean(self):
        cleaned_data = super().clean()
        plan = cleaned_data.get("recurrence_plan")
        if plan is not None:
            if plan.asset_id != self.asset.pk or plan.organization_id != self.organization.pk:
                raise ValidationError("Plano de recorrência inválido para este ativo.")
            if WorkOrder.objects.filter(
                recurrence_plan=plan,
                status__in=WorkOrder.ACTIVE_STATUSES,
            ).exists():
                self.add_error(
                    "recurrence_plan",
                    "Este plano já possui uma OS aberta ou em andamento.",
                )
            # Herda automaticamente o template do plano
            cleaned_data["checklist_template"] = plan.checklist_template
        return cleaned_data
