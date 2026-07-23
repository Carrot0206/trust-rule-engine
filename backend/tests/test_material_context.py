from __future__ import annotations

import unittest

from backend.models.schemas import ExtractedMaterial, MaterialSegment
from backend.services.material_context import select_material_context
from backend.tests.test_script_executor import make_rule


def make_material(
    name: str,
    material_type: str,
    file_kind: str,
    segment_count: int,
) -> ExtractedMaterial:
    return ExtractedMaterial(
        material_name=name,
        material_type=material_type,
        file_kind=file_kind,
        segments=[
            MaterialSegment(
                location=f"字段.{index}",
                text=f"值{index}",
                raw_location=f"raw.{index}",
                raw_text=str(index),
            )
            for index in range(segment_count)
        ],
    )


class MaterialContextTest(unittest.TestCase):
    def test_selected_materials_keep_all_segments(self):
        rule = make_rule("required").model_copy(
            update={"applicable_materials": ["申报模板", "申请书"]}
        )
        template = make_material("初始登记申报模板.json", "申报模板", "json", 100)
        application = make_material("初始登记申请书.docx", "申请书", "docx", 30)
        unrelated = make_material("信托文件样本.docx", "信托文件样本", "docx", 10)

        selected, names = select_material_context(
            [rule],
            [template, application, unrelated],
        )

        self.assertEqual(names, [template.material_name, application.material_name])
        self.assertEqual([len(material.segments) for material in selected], [100, 30])
        self.assertEqual(selected[0].segments[-1].raw_location, "raw.99")
        self.assertEqual(selected[1].segments[-1].raw_text, "29")

    def test_no_matching_material_uses_all_materials_without_cropping(self):
        rule = make_rule("required").model_copy(
            update={"applicable_materials": ["清算报告"]}
        )
        template = make_material("初始登记申报模板.json", "申报模板", "json", 100)
        application = make_material("初始登记申请书.docx", "申请书", "docx", 30)

        selected, names = select_material_context([rule], [template, application])

        self.assertEqual(names, [template.material_name, application.material_name])
        self.assertEqual([len(material.segments) for material in selected], [100, 30])


if __name__ == "__main__":
    unittest.main()
