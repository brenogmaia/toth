from __future__ import annotations

from decimal import Decimal

PMOC_VERTICAL_KEY = "pmoc"
PMOC_METADATA_NAMESPACE = "pmoc"
BTU_PER_TR = Decimal("12000")

EQUIPMENT_TYPE_CHOICES = (
    ("split_hi_wall", "Split Hi-Wall"),
    ("split_piso_teto", "Split Piso-Teto"),
    ("split_cassete", "Split Cassete"),
    ("split_duto", "Split Duto"),
    ("vrf_vrv", "VRF / VRV"),
    ("self_contained", "Self Contained"),
    ("fan_coil", "Fan Coil"),
    ("chiller", "Chiller"),
    ("acj_janela", "ACJ / Janela"),
    ("other", "Outro"),
)
EQUIPMENT_TYPE_LABELS = dict(EQUIPMENT_TYPE_CHOICES)

REFRIGERANT_GAS_CHOICES = (
    ("R-410A", "R-410A"),
    ("R-32", "R-32"),
    ("R-22", "R-22"),
    ("R-134a", "R-134a"),
    ("R-407C", "R-407C"),
    ("other", "Outro"),
)
REFRIGERANT_GAS_LABELS = dict(REFRIGERANT_GAS_CHOICES)

PMOC_MANAGED_ASSET_FIELDS = (
    "equipment_type",
    "capacity_btu",
    "environment",
    "brand",
    "model_name",
    "serial_number",
    "refrigerant_gas",
)
