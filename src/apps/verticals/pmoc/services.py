from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db import transaction

from apps.core.models import Asset, Organization
from apps.operations.models import ChecklistItem, ChecklistTemplate
from apps.verticals.registry import (
    VerticalChecklistPresetInfo,
    VerticalPresetInstallResult,
)

from .constants import (
    BTU_PER_TR,
    EQUIPMENT_TYPE_LABELS,
    PMOC_METADATA_NAMESPACE,
    PMOC_VERTICAL_KEY,
    REFRIGERANT_GAS_LABELS,
)


@dataclass(frozen=True)
class SiteThermalLoadSummary:
    equipment_count: int
    equipment_with_btu_count: int
    total_btu: int
    total_tr: Decimal

    @property
    def equipment_without_btu_count(self) -> int:
        return max(0, self.equipment_count - self.equipment_with_btu_count)

    @property
    def total_btu_formatted(self) -> str:
        return format_btu_ptbr(self.total_btu)

    @property
    def total_tr_formatted(self) -> str:
        return format_tr_ptbr(self.total_tr)


PMOC_CHECKLIST_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "preset_key": "pmoc_monthly",
        "name": "PMOC — Rotina Mensal (Portaria 3.523/GM)",
        "description": (
            "Rotina mensal preventiva de climatização conforme Portaria MS nº 3.523/GM "
            "e Lei nº 13.589/2018."
        ),
        "suggested_interval_days": 30,
        "suggested_lead_time_days": 7,
        "normative_ref": "Portaria 3.523/GM",
        "items": (
            (1, "Limpeza e inspeção dos filtros de ar", ChecklistItem.ItemType.OK_NOK_NA, True, False),
            (
                2,
                "Verificação e limpeza da bandeja e dreno de condensado",
                ChecklistItem.ItemType.OK_NOK_NA,
                True,
                False,
            ),
            (
                3,
                "Inspeção visual da serpentina, gabinete e aletas",
                ChecklistItem.ItemType.OK_NOK_NA,
                True,
                False,
            ),
            (
                4,
                "Verificação de ruídos, vibrações e fixação do equipamento",
                ChecklistItem.ItemType.OK_NOK_NA,
                True,
                False,
            ),
            (
                5,
                "Teste de comandos e termostato",
                ChecklistItem.ItemType.OK_NOK_NA,
                True,
                False,
            ),
            (
                6,
                "Temperatura de insuflamento (°C)",
                ChecklistItem.ItemType.NUMBER,
                True,
                False,
            ),
            (
                7,
                "Temperatura de retorno (°C)",
                ChecklistItem.ItemType.NUMBER,
                True,
                False,
            ),
            (
                8,
                "Produto sanitizante / Lote",
                ChecklistItem.ItemType.TEXT,
                False,
                False,
            ),
        ),
    },
    {
        "preset_key": "pmoc_semiannual",
        "name": "PMOC — Higienização Profunda Semestral",
        "description": (
            "Higienização química completa semestral de evaporadora, condensadora e linha "
            "de dreno conforme Portaria MS nº 3.523/GM."
        ),
        "suggested_interval_days": 180,
        "suggested_lead_time_days": 15,
        "normative_ref": "Portaria 3.523/GM",
        "items": (
            (
                1,
                "Higienização química da evaporadora",
                ChecklistItem.ItemType.OK_NOK_NA,
                True,
                True,
            ),
            (
                2,
                "Higienização da condensadora",
                ChecklistItem.ItemType.OK_NOK_NA,
                True,
                True,
            ),
            (
                3,
                "Desobstrução e sanitização completa de bandeja e linha de dreno",
                ChecklistItem.ItemType.OK_NOK_NA,
                True,
                False,
            ),
            (
                4,
                "Verificação de isolamento térmico e estanqueidade",
                ChecklistItem.ItemType.OK_NOK_NA,
                True,
                False,
            ),
            (
                5,
                "Corrente elétrica do compressor (A)",
                ChecklistItem.ItemType.NUMBER,
                True,
                False,
            ),
            (
                6,
                "Temperatura de insuflamento (°C)",
                ChecklistItem.ItemType.NUMBER,
                True,
                False,
            ),
            (
                7,
                "Produto bactericida / Registro ANVISA e Lote",
                ChecklistItem.ItemType.TEXT,
                False,
                False,
            ),
            (
                8,
                "Peças ou insumos substituídos",
                ChecklistItem.ItemType.TEXT,
                False,
                False,
            ),
        ),
    },
)


def btu_to_tr(capacity_btu: int) -> Decimal:
    if capacity_btu <= 0:
        return Decimal("0.00")
    return (Decimal(capacity_btu) / BTU_PER_TR).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def format_btu_ptbr(capacity_btu: int) -> str:
    return f"{int(capacity_btu):,}".replace(",", ".")


def format_tr_ptbr(tr_value: Decimal) -> str:
    quantized = tr_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{quantized:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _parse_positive_int(raw_value: Any) -> int | None:
    if raw_value is None or isinstance(raw_value, bool):
        return None
    try:
        parsed = int(raw_value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def get_pmoc_asset_display(asset: Asset) -> dict[str, Any] | None:
    """Retorna os atributos PMOC do ativo formatados para exibição ou None se vazio."""
    metadata = asset.metadata if isinstance(asset.metadata, dict) else {}
    pmoc = metadata.get(PMOC_METADATA_NAMESPACE)
    if not isinstance(pmoc, dict) or not pmoc:
        return None

    equipment_type_raw = str(pmoc.get("equipment_type") or "").strip()
    gas_raw = str(pmoc.get("refrigerant_gas") or "").strip()
    capacity_btu = _parse_positive_int(pmoc.get("capacity_btu"))
    capacity_tr = btu_to_tr(capacity_btu) if capacity_btu is not None else None

    environment = str(pmoc.get("environment") or "").strip()
    brand = str(pmoc.get("brand") or "").strip()
    model_name = str(pmoc.get("model_name") or "").strip()
    serial_number = str(pmoc.get("serial_number") or "").strip()

    has_known_data = any(
        [
            equipment_type_raw,
            capacity_btu is not None,
            environment,
            brand,
            model_name,
            serial_number,
            gas_raw,
        ]
    )
    if not has_known_data:
        return None

    return {
        "equipment_type": equipment_type_raw,
        "equipment_type_label": EQUIPMENT_TYPE_LABELS.get(equipment_type_raw, equipment_type_raw),
        "capacity_btu": capacity_btu,
        "capacity_btu_formatted": format_btu_ptbr(capacity_btu) if capacity_btu is not None else "",
        "capacity_tr": capacity_tr,
        "capacity_tr_formatted": format_tr_ptbr(capacity_tr) if capacity_tr is not None else "",
        "environment": environment,
        "brand": brand,
        "model_name": model_name,
        "serial_number": serial_number,
        "refrigerant_gas": gas_raw,
        "refrigerant_gas_label": REFRIGERANT_GAS_LABELS.get(gas_raw, gas_raw),
    }


def calculate_site_thermal_load(assets: Iterable[Asset]) -> SiteThermalLoadSummary:
    """
    Calcula o resumo de carga térmica instalada na unidade considerando todos os ativos
    ativos (`is_active=True` e `status != 'inactive'`) com bloco PMOC preenchido.
    Equipamentos em manutenção (`status == 'maintenance'`) permanecem contabilizados
    na carga térmica instalada da unidade.
    """
    equipment_count = 0
    equipment_with_btu_count = 0
    total_btu = 0

    for asset in assets:
        if not asset.is_active or asset.status == Asset.Status.INACTIVE:
            continue
        display = get_pmoc_asset_display(asset)
        if display is None:
            continue
        equipment_count += 1
        if display["capacity_btu"] is not None:
            equipment_with_btu_count += 1
            total_btu += display["capacity_btu"]

    return SiteThermalLoadSummary(
        equipment_count=equipment_count,
        equipment_with_btu_count=equipment_with_btu_count,
        total_btu=total_btu,
        total_tr=btu_to_tr(total_btu),
    )


def get_pmoc_checklist_presets_info() -> tuple[VerticalChecklistPresetInfo, ...]:
    return tuple(
        VerticalChecklistPresetInfo(
            key=preset["preset_key"],
            name=preset["name"],
            description=preset["description"],
            suggested_interval_days=preset["suggested_interval_days"],
            suggested_lead_time_days=preset["suggested_lead_time_days"],
        )
        for preset in PMOC_CHECKLIST_PRESETS
    )


@transaction.atomic
def install_pmoc_checklist_pack(organization: Organization) -> VerticalPresetInstallResult:
    """
    Instala de forma idempotente os templates oficiais PMOC (Portaria 3.523/GM)
    para a organização, identificando cada preset por `(organization, vertical, preset_key)`
    sem jamais sobrescrever customizações manuais feitas pelo cliente.
    """
    created = 0
    existing = 0
    installed_names: list[str] = []

    for preset in PMOC_CHECKLIST_PRESETS:
        preset_key = preset["preset_key"]
        already = (
            ChecklistTemplate.objects.for_organization(organization)
            .filter(
                metadata__vertical=PMOC_VERTICAL_KEY,
                metadata__preset_key=preset_key,
            )
            .first()
        )
        if already is not None:
            existing += 1
            installed_names.append(already.name)
            continue

        template = ChecklistTemplate.objects.create(
            organization=organization,
            name=preset["name"],
            description=preset["description"],
            is_active=True,
            metadata={
                "vertical": PMOC_VERTICAL_KEY,
                "preset_key": preset_key,
                "suggested_interval_days": preset["suggested_interval_days"],
                "suggested_lead_time_days": preset["suggested_lead_time_days"],
                "normative_ref": preset["normative_ref"],
            },
        )
        ChecklistItem.objects.bulk_create(
            [
                ChecklistItem(
                    template=template,
                    order=order,
                    label=label,
                    item_type=item_type,
                    is_required=is_required,
                    requires_photo=requires_photo,
                )
                for order, label, item_type, is_required, requires_photo in preset["items"]
            ]
        )
        created += 1
        installed_names.append(template.name)

    return VerticalPresetInstallResult(
        vertical_key=PMOC_VERTICAL_KEY,
        created=created,
        existing=existing,
        template_names=tuple(installed_names),
    )
