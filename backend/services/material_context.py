from __future__ import annotations

from ..models.schemas import ExtractedMaterial
from .rule_library import LibraryRule


def _material_matches(material: ExtractedMaterial, label: str) -> bool:
    label = str(label or "").strip()
    haystack = f"{material.material_name} {material.material_type}"
    if not label or label in haystack or material.material_type in label:
        return True
    if "模板" in label and material.material_type == "申报模板":
        return True
    if "申请书" in label and material.material_type == "申请书":
        return True
    if ("信托文件" in label or "信托合同" in label) and material.material_type == "信托文件样本":
        return True
    if ("清算报告" in label or "附件" in label) and material.material_type == "其他附件":
        return True
    return False


def select_material_context(
    rules: list[LibraryRule],
    materials: list[ExtractedMaterial],
) -> tuple[list[ExtractedMaterial], list[str]]:
    labels = [label for rule in rules for label in rule.applicable_materials]
    selected_materials = [
        material
        for material in materials
        if not labels or any(_material_matches(material, label) for label in labels)
    ]
    if not selected_materials:
        selected_materials = list(materials)
    return selected_materials, [material.material_name for material in selected_materials]
