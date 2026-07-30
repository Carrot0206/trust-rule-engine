from __future__ import annotations

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from backend.services.report_template_service import (
    REPORT_TYPE,
    archive_template,
    create_draft,
    create_template,
    default_template_definition,
    get_default_template,
    get_template,
    publish_template,
    resolve_render_context,
    save_draft,
    validate_template,
)
from backend.services.report_template_renderer import render_document_html, render_document_pdf
from backend.storage import database


class ReportTemplateServiceTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "rule_engine.db"
        database.init_db()

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_default_templates_are_idempotent(self):
        database.init_db()
        with database.read_connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM report_templates").fetchone()[0], 4)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM report_template_defaults").fetchone()[0], 4)
        for process in ("pre_registration", "pre_report", "initial", "termination"):
            template = get_default_template(process)
            self.assertIsNotNone(template)
            self.assertEqual(template["status"], "published")
            self.assertTrue(template["is_default"])

    def test_template_lifecycle_locking_and_default_switch(self):
        created = create_template(
            {"template_code": "CUSTOM-PRE", "name": "自定义预登记模板", "process": "pre_registration"},
            "模板管理员",
        )
        draft = created["versions"][0]
        definition = deepcopy(draft["definition"])
        definition["sections"][0]["title"] = "自定义报告标题"
        saved = save_draft(created["template_id"], draft["template_version_id"], definition, 1)
        self.assertEqual(saved["lock_version"], 2)
        with self.assertRaisesRegex(RuntimeError, "其他人修改"):
            save_draft(created["template_id"], draft["template_version_id"], definition, 1)
        published = publish_template(created["template_id"], draft["template_version_id"], "模板管理员")
        self.assertEqual(published["version_no"], 1)
        self.assertEqual(get_default_template("pre_registration")["template_id"], created["template_id"])
        with self.assertRaisesRegex(RuntimeError, "默认模板不能归档"):
            archive_template(created["template_id"])

        next_draft = create_draft(created["template_id"], published["template_version_id"], "模板管理员")
        publish_template(created["template_id"], next_draft["template_version_id"], "模板管理员")
        detail = get_template(created["template_id"])
        statuses = {item["template_version_id"]: item["status"] for item in detail["versions"]}
        self.assertEqual(statuses[published["template_version_id"]], "superseded")

        replacement = create_template(
            {"template_code": "CUSTOM-PRE-2", "name": "替代模板", "process": "pre_registration"},
            "模板管理员",
        )
        replacement_draft = replacement["versions"][0]
        publish_template(replacement["template_id"], replacement_draft["template_version_id"], "模板管理员")
        archived = archive_template(created["template_id"])
        self.assertEqual(archived["status"], "archived")

    def test_schema_validation_rejects_unknown_types_and_html(self):
        definition = default_template_definition("termination")
        definition["sections"][0]["config"]["subtitle"] = "{{unknown.value}}"
        definition["sections"][1]["config"]["fields"][0]["variable"] = "issues.confirmed"
        definition["sections"].append({
            "section_id": "unsafe-text", "title": "说明", "type": "text",
            "enabled": True, "show_when": "always",
            "config": {"content": "<script>alert(1)</script>"},
        })
        result = validate_template(definition, "termination", REPORT_TYPE)
        self.assertFalse(result["valid"])
        messages = "；".join(item["message"] for item in result["errors"])
        self.assertIn("未知变量", messages)
        self.assertIn("标量变量", messages)
        self.assertIn("HTML", messages)

    def test_single_case_metric_resolution_and_zero_denominator(self):
        snapshot = {
            "case": {
                "case_id": "case-1", "process": "initial", "product_name": "测试产品",
                "product_code": "P-1", "institution_name": "测试机构", "created_at": 1,
            },
            "run": {"task_id": "task-1", "review_mode": "all", "total_rules": 10, "started_at": 10, "finished_at": 20},
            "conclusion": "发现审核问题", "overall_risk": "中风险",
            "statistics": {
                "ai_issue_count": 4, "confirmed_issue_count": 3, "manual_issue_count": 1,
                "disposed_count": 4, "ignored_issue_count": 1, "false_positive_count": 1,
                "incomplete_count": 2,
            },
            "comments": {}, "issues": [], "incomplete_results": [],
        }
        context = resolve_render_context(snapshot, default_template_definition("initial"), "审查员", 100)
        metrics = context["metrics"]
        self.assertEqual(metrics["review.adoption_rate"]["value"], 50.0)
        self.assertEqual(metrics["review.adoption_rate"]["numerator"], 2)
        self.assertEqual(metrics["review.adoption_rate"]["denominator"], 4)
        self.assertEqual(metrics["review.incomplete_rate"]["value"], 20.0)
        self.assertEqual(metrics["review.incomplete_rate"]["definition_version"], "1.0")

        snapshot["statistics"]["disposed_count"] = 0
        snapshot["run"]["total_rules"] = 0
        empty = resolve_render_context(snapshot, default_template_definition("initial"), "审查员", 100)["metrics"]
        self.assertIsNone(empty["review.adoption_rate"]["value"])
        self.assertIsNone(empty["review.incomplete_rate"]["value"])

    def test_html_renderer_formats_missing_evidence_and_priorities_for_readers(self):
        sections = [
            {
                "type": "issue_list",
                "title": "未采纳的AI提示",
                "items": [{
                    "issue_id": "ISSUE-0004",
                    "risk_level": "中风险",
                    "issue_summary": "产品基本信息未填写",
                    "issue_location": [{"material_name": "", "location": "产品基本信息", "value": "缺失:产品基本信息"}],
                    "disposition": {"status": "false_positive", "comment": "该表已经填写"},
                }],
            },
            {
                "type": "ai_narrative",
                "title": "整改建议",
                "content": [
                    {"priority": "low", "suggestion": "低优先级建议"},
                    {"priority": "high", "suggestion": "高优先级建议"},
                    {"priority": "medium", "suggestion": "中优先级建议"},
                ],
            },
        ]

        rendered = render_document_html(sections)

        self.assertIn("缺失项", rendered)
        self.assertIn("未识别到该项", rendered)
        self.assertNotIn("缺失:产品基本信息", rendered)
        self.assertIn("高优先级", rendered)
        self.assertNotIn(">high<", rendered)
        self.assertIn("evidence-entry", rendered)
        self.assertLess(rendered.index("高优先级建议"), rendered.index("中优先级建议"))
        self.assertLess(rendered.index("中优先级建议"), rendered.index("低优先级建议"))

    def test_story_pdf_renders_chinese_pagination_and_long_issues(self):
        import fitz

        sections = [
            {"type": "title", "heading": "信托产品登记审核报告", "subtitle": "事前报告 · 测试产品"},
            {
                "type": "metric_grid",
                "title": "审核统计",
                "metrics": [
                    {"display": "2项", "name": "AI提示数"},
                    {"display": "50%", "name": "采纳率"},
                ],
            },
            {
                "type": "issue_list",
                "title": "问题清单",
                "items": [
                    {
                        "issue_id": "ISSUE-0004",
                        "risk_level": "中风险",
                        "issue_summary": "产品基本信息未填写",
                        "issue_location": [{"material_name": "", "location": "产品基本信息", "value": "缺失:产品基本信息"}],
                        "disposition": {"status": "false_positive"},
                    },
                    {
                        "issue_id": "ISSUE-LONG",
                        "risk_level": "高风险",
                        "issue_summary": "超长证据分页测试",
                        "issue_location": [{"material_name": "测试材料", "location": "正文", "value": "长文本" * 1200}],
                        "disposition": {"status": "adopted"},
                    },
                ],
            },
            {
                "type": "ai_narrative",
                "title": "整改建议",
                "content": [{"priority": "high", "suggestion": "补充材料"}],
            },
        ]

        content = render_document_pdf(sections)
        document = fitz.open(stream=content, filetype="pdf")
        full_text = "\n".join(page.get_text() for page in document)

        self.assertTrue(content.startswith(b"%PDF-"))
        self.assertGreaterEqual(len(document), 2)
        self.assertIn("ISSUE-0004", full_text)
        self.assertNotIn("I S S U E", full_text)
        self.assertIn("未识别到该项", full_text)
        self.assertNotIn("缺失:产品基本信息", full_text)
        self.assertIn("高优先级", full_text)
        self.assertNotIn("high", full_text)
        self.assertGreater(full_text.count("长文本"), 1000)
        for page_number, page in enumerate(document, 1):
            text = page.get_text()
            self.assertIn("信托产品登记审核报告", text)
            self.assertIn(f"第 {page_number} 页 / 共 {len(document)} 页", text)
            self.assertAlmostEqual(page.rect.width, 595, delta=1)
            self.assertAlmostEqual(page.rect.height, 842, delta=1)


if __name__ == "__main__":
    unittest.main()
