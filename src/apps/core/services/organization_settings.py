from __future__ import annotations

from typing import Any

from apps.core.models import Organization

COUNCIL_TYPE_CHOICES = (
    ("", "---------"),
    ("CREA", "CREA"),
    ("CFT", "CFT"),
    ("CRT", "CRT"),
    ("Outro", "Outro"),
)

INSTITUTIONAL_FIELDS = (
    "trade_name",
    "phone",
    "email",
    "address",
    "website",
)

RT_FIELDS = (
    "name",
    "title",
    "council_type",
    "council_registration",
    "default_art_trt",
    "phone",
    "email",
)


def _get_settings_dict(organization: Organization) -> dict[str, Any]:
    return dict(organization.settings) if isinstance(organization.settings, dict) else {}


def get_organization_institutional_profile(organization: Organization) -> dict[str, str]:
    raw = _get_settings_dict(organization).get("institutional")
    section = raw if isinstance(raw, dict) else {}
    return {field: str(section.get(field) or "").strip() for field in INSTITUTIONAL_FIELDS}


def get_organization_rt_profile(organization: Organization) -> dict[str, str]:
    raw = _get_settings_dict(organization).get("technical_responsible")
    section = raw if isinstance(raw, dict) else {}
    return {field: str(section.get(field) or "").strip() for field in RT_FIELDS}


def build_updated_organization_settings(
    organization: Organization,
    *,
    enabled_verticals: list[str],
    institutional: dict[str, str],
    technical_responsible: dict[str, str],
) -> dict[str, Any]:
    """
    Atualiza `enabled_verticals`, `institutional` e `technical_responsible` em
    `Organization.settings` preservando todas as demais chaves pré-existentes.
    """
    merged = _get_settings_dict(organization)
    merged["enabled_verticals"] = list(dict.fromkeys(enabled_verticals))

    existing_inst = merged.get("institutional")
    inst_dict = dict(existing_inst) if isinstance(existing_inst, dict) else {}
    for field in INSTITUTIONAL_FIELDS:
        val = (institutional.get(field) or "").strip()
        if val:
            inst_dict[field] = val
        else:
            inst_dict.pop(field, None)
    if inst_dict:
        merged["institutional"] = inst_dict
    else:
        merged.pop("institutional", None)

    existing_rt = merged.get("technical_responsible")
    rt_dict = dict(existing_rt) if isinstance(existing_rt, dict) else {}
    for field in RT_FIELDS:
        val = (technical_responsible.get(field) or "").strip()
        if val:
            rt_dict[field] = val
        else:
            rt_dict.pop(field, None)
    if rt_dict:
        merged["technical_responsible"] = rt_dict
    else:
        merged.pop("technical_responsible", None)

    return merged
