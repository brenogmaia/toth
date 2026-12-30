from __future__ import annotations

from django import forms

from apps.core.forms import INPUT_CLASS

from .constants import (
    EQUIPMENT_TYPE_CHOICES,
    PMOC_METADATA_NAMESPACE,
    REFRIGERANT_GAS_CHOICES,
)


class PmocAssetSpecsForm(forms.Form):
    """Sub-formulário tipado da vertical PMOC para atributos de climatização do Ativo."""

    equipment_type = forms.ChoiceField(
        label="Tipo de equipamento",
        required=False,
        choices=(("", "---------"), *EQUIPMENT_TYPE_CHOICES),
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    capacity_btu = forms.IntegerField(
        label="Capacidade térmica (BTU/h)",
        required=False,
        min_value=1,
        max_value=50_000_000,
        localize=False,
        error_messages={
            "min_value": "A capacidade em BTU/h deve ser um número inteiro positivo.",
            "invalid": "Informe um número inteiro válido em BTU/h (ex.: 18000).",
        },
        widget=forms.NumberInput(
            attrs={
                "class": INPUT_CLASS,
                "min": 1,
                "step": 1,
                "placeholder": "Ex.: 18000",
            }
        ),
    )
    environment = forms.CharField(
        label="Ambiente / Setor",
        required=False,
        max_length=120,
        widget=forms.TextInput(
            attrs={
                "class": INPUT_CLASS,
                "placeholder": "Ex.: Consultório 02, Recepção",
            }
        ),
    )
    brand = forms.CharField(
        label="Marca",
        required=False,
        max_length=80,
        widget=forms.TextInput(
            attrs={
                "class": INPUT_CLASS,
                "placeholder": "Ex.: Daikin, Carrier, LG",
            }
        ),
    )
    model_name = forms.CharField(
        label="Modelo",
        required=False,
        max_length=120,
        widget=forms.TextInput(
            attrs={
                "class": INPUT_CLASS,
                "placeholder": "Ex.: Inverter 18k",
            }
        ),
    )
    serial_number = forms.CharField(
        label="Nº de série",
        required=False,
        max_length=120,
        widget=forms.TextInput(
            attrs={
                "class": INPUT_CLASS,
                "placeholder": "Opcional",
            }
        ),
    )
    refrigerant_gas = forms.ChoiceField(
        label="Fluido refrigerante (Gás)",
        required=False,
        choices=(("", "---------"), *REFRIGERANT_GAS_CHOICES),
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )

    def __init__(self, *args, instance=None, **kwargs):
        kwargs.setdefault("prefix", "vertical_pmoc")
        if instance is not None and "initial" not in kwargs:
            metadata = instance.metadata if isinstance(instance.metadata, dict) else {}
            pmoc_data = metadata.get(PMOC_METADATA_NAMESPACE)
            if isinstance(pmoc_data, dict):
                kwargs["initial"] = {
                    "equipment_type": pmoc_data.get("equipment_type", ""),
                    "capacity_btu": pmoc_data.get("capacity_btu"),
                    "environment": pmoc_data.get("environment", ""),
                    "brand": pmoc_data.get("brand", ""),
                    "model_name": pmoc_data.get("model_name", ""),
                    "serial_number": pmoc_data.get("serial_number", ""),
                    "refrigerant_gas": pmoc_data.get("refrigerant_gas", ""),
                }
        super().__init__(*args, **kwargs)

    def to_metadata_dict(self, existing_namespace_data: dict | None = None) -> dict:
        """
        Retorna o dicionário atualizado para `Asset.metadata["pmoc"]`,
        preservando eventuais sub-chaves extras pré-existentes dentro do namespace
        e removendo apenas os campos conhecidos que foram deixados vazios.
        """
        merged = dict(existing_namespace_data) if isinstance(existing_namespace_data, dict) else {}
        cleaned = self.cleaned_data

        for str_field in (
            "equipment_type",
            "environment",
            "brand",
            "model_name",
            "serial_number",
            "refrigerant_gas",
        ):
            val = (cleaned.get(str_field) or "").strip()
            if val:
                merged[str_field] = val
            else:
                merged.pop(str_field, None)

        capacity_btu = cleaned.get("capacity_btu")
        if capacity_btu is not None:
            merged["capacity_btu"] = int(capacity_btu)
        else:
            merged.pop("capacity_btu", None)

        return merged
