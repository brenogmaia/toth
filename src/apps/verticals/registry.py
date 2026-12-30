from __future__ import annotations

from abc import ABC
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from django import forms


@dataclass(frozen=True)
class VerticalPanel:
    """Painel visual renderizável em telas de detalhe (Asset, Site, etc.)."""

    vertical_key: str
    title: str
    template_name: str
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VerticalAssetFormSection:
    """Seção de sub-formulário injetada dinamicamente no formulário de Ativo."""

    vertical_key: str
    title: str
    form: forms.Form
    template_name: str | None = None
    plugin: "VerticalPlugin | None" = None


@dataclass(frozen=True)
class VerticalChecklistPresetInfo:
    """Metadados descritivos de um template de checklist oferecido por uma vertical."""

    key: str
    name: str
    description: str
    suggested_interval_days: int
    suggested_lead_time_days: int


@dataclass(frozen=True)
class VerticalPresetInstallResult:
    """Resultado da instalação idempotente de um pacote de checklists de vertical."""

    vertical_key: str
    created: int
    existing: int
    template_names: tuple[str, ...] = ()


class VerticalPlugin(ABC):
    """Contrato base para cartuchos plugáveis de verticais de negócio."""

    key: str = ""
    name: str = ""
    short_label: str = ""
    description: str = ""
    metadata_namespace: str = ""

    asset_form_section_title: str = ""
    asset_form_template: str | None = None

    has_checklist_pack: bool = False
    checklist_pack_label: str = ""
    checklist_pack_description: str = ""

    def get_metadata_namespace(self) -> str:
        return self.metadata_namespace or self.key

    # ------------------------------------------------------------------
    # Extensões de Ativo (Asset)
    # ------------------------------------------------------------------
    def build_asset_form(
        self,
        data=None,
        *,
        instance=None,
        organization=None,
    ) -> forms.Form | None:
        return None

    def extract_asset_metadata(
        self,
        form: forms.Form,
        existing_namespace_data: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        return existing_namespace_data

    def get_asset_detail_panel(self, asset) -> VerticalPanel | None:
        return None

    # ------------------------------------------------------------------
    # Extensões de Unidade (Site)
    # ------------------------------------------------------------------
    def get_site_detail_panel(self, site, assets: Iterable[Any]) -> VerticalPanel | None:
        return None

    # ------------------------------------------------------------------
    # Extensões de Checklists
    # ------------------------------------------------------------------
    def get_checklist_presets(self) -> tuple[VerticalChecklistPresetInfo, ...]:
        return ()

    def install_checklist_pack(self, organization) -> VerticalPresetInstallResult:
        return VerticalPresetInstallResult(
            vertical_key=self.key,
            created=0,
            existing=0,
            template_names=(),
        )


class VerticalRegistry:
    """Registro central agnóstico de cartuchos de verticais."""

    def __init__(self) -> None:
        self._plugins: dict[str, VerticalPlugin] = {}

    def register(self, plugin: VerticalPlugin) -> None:
        if not plugin.key:
            raise ValueError("VerticalPlugin precisa definir 'key'.")
        self._plugins[plugin.key] = plugin

    def get(self, key: str) -> VerticalPlugin | None:
        return self._plugins.get(key)

    def all(self) -> list[VerticalPlugin]:
        return list(self._plugins.values())

    def keys(self) -> list[str]:
        return list(self._plugins.keys())

    def get_enabled_keys(self, organization) -> list[str]:
        if organization is None:
            return []
        settings_dict = organization.settings if isinstance(organization.settings, dict) else {}
        raw_enabled = settings_dict.get("enabled_verticals")
        if not isinstance(raw_enabled, list):
            return []
        return [key for key in raw_enabled if isinstance(key, str) and key in self._plugins]

    def is_enabled(self, organization, key: str) -> bool:
        return key in self.get_enabled_keys(organization)

    def get_active_plugins(self, organization) -> list[VerticalPlugin]:
        return [self._plugins[key] for key in self.get_enabled_keys(organization)]

    def build_asset_form_sections(
        self,
        organization,
        data=None,
        *,
        instance=None,
    ) -> list[VerticalAssetFormSection]:
        sections: list[VerticalAssetFormSection] = []
        for plugin in self.get_active_plugins(organization):
            form = plugin.build_asset_form(data=data, instance=instance, organization=organization)
            if form is not None:
                sections.append(
                    VerticalAssetFormSection(
                        vertical_key=plugin.key,
                        title=plugin.asset_form_section_title or plugin.name,
                        form=form,
                        template_name=plugin.asset_form_template,
                        plugin=plugin,
                    )
                )
        return sections

    def apply_asset_form_sections_to_metadata(
        self,
        base_metadata: dict[str, Any] | None,
        sections: list[VerticalAssetFormSection],
    ) -> dict[str, Any]:
        """
        Mescla os dados das seções de verticais ativas em `Asset.metadata`,
        preservando integralmente quaisquer chaves pré-existentes fora das verticais editadas
        e também sub-chaves extras dentro de cada namespace.
        """
        merged: dict[str, Any] = dict(base_metadata) if isinstance(base_metadata, dict) else {}
        for section in sections:
            plugin = section.plugin or self.get(section.vertical_key)
            if plugin is None:
                continue
            namespace = plugin.get_metadata_namespace()
            existing_ns = merged.get(namespace)
            existing_ns_dict = dict(existing_ns) if isinstance(existing_ns, dict) else {}
            updated_ns = plugin.extract_asset_metadata(
                section.form,
                existing_namespace_data=existing_ns_dict,
            )
            if updated_ns:
                merged[namespace] = updated_ns
            else:
                merged.pop(namespace, None)
        return merged

    def get_asset_detail_panels(self, organization, asset) -> list[VerticalPanel]:
        panels: list[VerticalPanel] = []
        for plugin in self.get_active_plugins(organization):
            panel = plugin.get_asset_detail_panel(asset)
            if panel is not None:
                panels.append(panel)
        return panels

    def get_site_detail_panels(self, organization, site, assets: Iterable[Any]) -> list[VerticalPanel]:
        asset_list = list(assets)
        panels: list[VerticalPanel] = []
        for plugin in self.get_active_plugins(organization):
            panel = plugin.get_site_detail_panel(site, asset_list)
            if panel is not None:
                panels.append(panel)
        return panels

    def get_active_checklist_pack_plugins(self, organization) -> list[VerticalPlugin]:
        return [
            plugin
            for plugin in self.get_active_plugins(organization)
            if plugin.has_checklist_pack
        ]


vertical_registry = VerticalRegistry()
