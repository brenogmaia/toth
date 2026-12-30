from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from apps.verticals.registry import (
    VerticalChecklistPresetInfo,
    VerticalPanel,
    VerticalPlugin,
    VerticalPresetInstallResult,
)

from .constants import PMOC_METADATA_NAMESPACE, PMOC_VERTICAL_KEY
from .forms import PmocAssetSpecsForm
from .services import (
    calculate_site_thermal_load,
    get_pmoc_asset_display,
    get_pmoc_checklist_presets_info,
    install_pmoc_checklist_pack,
)


class PmocVerticalPlugin(VerticalPlugin):
    key = PMOC_VERTICAL_KEY
    name = "PMOC — Climatização"
    short_label = "PMOC"
    description = (
        "Plano de Manutenção, Operação e Controle para sistemas de climatização "
        "(Portaria MS nº 3.523/GM e Lei nº 13.589/2018), com especificações térmicas "
        "(BTU/h e TR), carga térmica por unidade e checklists normativos."
    )
    metadata_namespace = PMOC_METADATA_NAMESPACE

    asset_form_section_title = "Especificações PMOC (Climatização)"
    asset_form_template = "pmoc/partials/asset_form_section.html"

    has_checklist_pack = True
    checklist_pack_label = "Instalar Pacote PMOC (Portaria 3.523/GM)"
    checklist_pack_description = (
        "Instala os 2 templates padrão (Rotina Mensal 30d e Higienização Profunda Semestral 180d) "
        "sem sobrescrever customizações existentes."
    )

    def build_asset_form(self, data=None, *, instance=None, organization=None):
        return PmocAssetSpecsForm(data=data, instance=instance)

    def extract_asset_metadata(
        self,
        form: PmocAssetSpecsForm,
        existing_namespace_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return form.to_metadata_dict(existing_namespace_data=existing_namespace_data)

    def get_asset_detail_panel(self, asset) -> VerticalPanel | None:
        specs = get_pmoc_asset_display(asset)
        if specs is None:
            return None
        return VerticalPanel(
            vertical_key=self.key,
            title="Especificações PMOC (Climatização)",
            template_name="pmoc/partials/asset_detail_panel.html",
            context={"pmoc": specs, "asset": asset},
        )

    def get_site_detail_panel(self, site, assets: Iterable[Any]) -> VerticalPanel | None:
        summary = calculate_site_thermal_load(assets)
        return VerticalPanel(
            vertical_key=self.key,
            title="Resumo de Carga Térmica PMOC",
            template_name="pmoc/partials/site_thermal_load_card.html",
            context={"thermal_load": summary, "site": site},
        )

    def get_checklist_presets(self) -> tuple[VerticalChecklistPresetInfo, ...]:
        return get_pmoc_checklist_presets_info()

    def install_checklist_pack(self, organization) -> VerticalPresetInstallResult:
        return install_pmoc_checklist_pack(organization)
