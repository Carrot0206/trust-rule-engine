from __future__ import annotations

import tempfile
import time
import unittest
import json
import sqlite3
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient
import fitz

from backend.app import app
from backend.services import material_store, rule_library
from backend.services.review_engine import TASK_MANAGER
from backend.services.ai_client import AIResponse
from backend.services.report_engine import REPORT_MANAGER
from backend.services.case_service import build_report
from backend.services.report_prompts import build_report_context
from backend.services.metric_registry import METRIC_DEFINITIONS
from backend.storage import database
from backend.tests.test_ai_executor import FakeClient


PROJECT_ROOT = Path(__file__).resolve().parents[3]


class FakeReportClient:
    async def chat(self, _messages):
        return AIResponse(
            content="{}",
            parsed={
                "executive_summary": "测试报告摘要",
                "key_risks": [],
                "incomplete_analysis": "",
                "remediation_suggestions": [],
            },
        )


class InvalidReportClient:
    async def chat(self, _messages):
        return AIResponse(
            content='{"key_risks":[{"references":[{"reference_type":"issue","reference_id":"AI-0006"}]}]}',
            parsed={
                "executive_summary": "包含无效引用",
                "key_risks": [{
                    "title": "风险",
                    "analysis": "分析",
                    "references": [{"reference_type": "issue", "reference_id": "AI-0006"}],
                }],
                "incomplete_analysis": {"summary": "", "items": []},
                "remediation_suggestions": [],
            },
        )


class CorrectingReportClient:
    def __init__(self):
        self.calls = 0

    async def chat(self, _messages):
        self.calls += 1
        if self.calls == 1:
            return AIResponse(
                content='{"key_risks":[{"references":[{"reference_type":"issue","reference_id":"AI-0006"}]}]}',
                parsed={
                    "executive_summary": "首次错误",
                    "key_risks": [{
                        "title": "风险",
                        "analysis": "分析",
                        "references": [{"reference_type": "issue", "reference_id": "AI-0006"}],
                    }],
                    "incomplete_analysis": {"summary": "", "items": []},
                    "remediation_suggestions": [],
                },
                input_tokens=10,
                output_tokens=5,
            )
        return AIResponse(
            content='{"executive_summary":"纠错成功","key_risks":[],"incomplete_analysis":{"summary":"","items":[]},"remediation_suggestions":[]}',
            parsed={
                "executive_summary": "纠错成功",
                "key_risks": [],
                "incomplete_analysis": {"summary": "", "items": []},
                "remediation_suggestions": [],
            },
            input_tokens=12,
            output_tokens=6,
        )


class RuleEngineApiTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_library_file = rule_library.RULE_LIBRARY_FILE
        self.original_db_path = database.DB_PATH
        self.original_material_dir = material_store.MATERIAL_UPLOAD_DIR
        rule_library.RULE_LIBRARY_FILE = Path(self.temp_dir.name) / "rules.json"
        database.DB_PATH = Path(self.temp_dir.name) / "rule_engine.db"
        material_store.MATERIAL_UPLOAD_DIR = Path(self.temp_dir.name) / "materials"
        TASK_MANAGER.client_override = None
        REPORT_MANAGER.client_override = FakeReportClient()
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

    def tearDown(self):
        TASK_MANAGER.client_override = None
        REPORT_MANAGER.client_override = None
        self.client_context.__exit__(None, None, None)
        rule_library.RULE_LIBRARY_FILE = self.original_library_file
        database.DB_PATH = self.original_db_path
        material_store.MATERIAL_UPLOAD_DIR = self.original_material_dir
        self.temp_dir.cleanup()

    @staticmethod
    def material_payload(value="10"):
        return [
            {
                "material_name": "预登记申报模板.json",
                "material_type": "申报模板",
                "file_kind": "json",
                "segments": [{"location": "表.A", "text": value}],
            }
        ]

    @staticmethod
    def script_rule_payload():
        return {
            "rule_id": "ENGINE-SCRIPT-001",
            "rule_name": "A字段必填",
            "process": "pre_registration",
            "review_method": "script",
            "applicable_materials": ["预登记申报模板"],
            "rule_object": "字段",
            "table_name": "表",
            "field_path": "表.A",
            "review_dimension": "法定要素完整性",
            "trigger_condition": "",
            "rule_text": "A字段必须填写。",
            "basis_text": "测试依据。",
            "risk_level": "中风险",
            "version": "V1.0",
            "enabled": True,
            "remarks": "",
            "operator": "required",
            "script_params": {},
            "special_prompt": "",
        }

    @classmethod
    def ai_rule_payload(cls):
        payload = cls.script_rule_payload()
        payload.update(
            {
                "rule_id": "ENGINE-AI-001",
                "rule_name": "AI语义审核",
                "review_method": "ai",
                "operator": "",
                "script_params": {},
                "special_prompt": "严格依据规则内容判断。",
            }
        )
        return payload

    def wait_for_status(self, task_id, expected, timeout=3):
        deadline = time.time() + timeout
        while time.time() < deadline:
            payload = self.client.get(f"/api/rule-engine/reviews/{task_id}").json()
            if payload["status"] in expected:
                return payload
            time.sleep(0.02)
        self.fail(f"任务未在限定时间进入 {expected}")

    def wait_for_report_job(self, job_id, timeout=3):
        deadline = time.time() + timeout
        while time.time() < deadline:
            payload = self.client.get(f"/api/rule-engine/reports/jobs/{job_id}").json()
            if payload["status"] in {"succeeded", "failed"}:
                return payload
            time.sleep(0.02)
        self.fail("报告生成任务未在限定时间结束")

    def test_empty_library_rejected_and_script_review_persists(self):
        empty = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "materials": self.material_payload()},
        )
        self.assertEqual(empty.status_code, 409)

        created_rule = self.client.post("/api/rule-library/rules", json=self.script_rule_payload())
        self.assertEqual(created_rule.status_code, 200, created_rule.text)
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "materials": self.material_payload()},
        )
        self.assertEqual(created.status_code, 202, created.text)
        task_id = created.json()["task_id"]

        self.client.patch("/api/rule-library/rules/ENGINE-SCRIPT-001/enabled", json={"enabled": False})
        task = self.wait_for_status(task_id, {"done"})
        self.assertEqual(task["rule_count"], 1)
        self.assertEqual(task["status_counts"]["passed"], 1)
        snapshot = database.get_snapshot(task["snapshot_id"])
        self.assertTrue(snapshot.rules[0].enabled)

        result = self.client.get(f"/api/rule-engine/reviews/{task_id}/result")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["summary"]["conclusion"], "未发现问题")
        self.assertEqual(len(result.json()["rule_results"]), 1)

        events = self.client.get(f"/api/rule-engine/reviews/{task_id}/events")
        self.assertEqual(events.status_code, 200)
        self.assertIn("event: task_finished", events.text)

    def test_failed_ai_batch_can_retry_with_original_snapshot(self):
        self.assertEqual(self.client.post("/api/rule-library/rules", json=self.ai_rule_payload()).status_code, 200)
        TASK_MANAGER.client_override = FakeClient(invalid=True)
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "materials": self.material_payload()},
        )
        task_id = created.json()["task_id"]
        first = self.wait_for_status(task_id, {"partial_failed"}, timeout=5)
        self.assertEqual(first["status_counts"]["error"], 1)

        self.client.delete("/api/rule-library/rules/ENGINE-AI-001")
        TASK_MANAGER.client_override = FakeClient()
        retried = self.client.post(f"/api/rule-engine/reviews/{task_id}/retry-failed")
        self.assertEqual(retried.status_code, 202, retried.text)
        final = self.wait_for_status(task_id, {"done"}, timeout=5)
        self.assertEqual(final["status_counts"]["passed"], 1)
        result = self.client.get(f"/api/rule-engine/reviews/{task_id}/result").json()
        self.assertEqual(result["summary"]["conclusion"], "未发现问题")

    def test_review_modes_filter_snapshot_and_execution(self):
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.ai_rule_payload()).status_code,
            200,
        )
        fake_client = FakeClient()
        TASK_MANAGER.client_override = fake_client

        ai_only = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "review_mode": "ai_only",
                "materials": self.material_payload(),
            },
        )
        self.assertEqual(ai_only.status_code, 202, ai_only.text)
        self.assertEqual(ai_only.json()["review_mode"], "ai_only")
        self.assertEqual(ai_only.json()["rule_count"], 1)
        ai_final = self.wait_for_status(ai_only.json()["task_id"], {"done"})
        self.assertEqual(ai_final["review_mode"], "ai_only")
        ai_result = self.client.get(
            f"/api/rule-engine/reviews/{ai_only.json()['task_id']}/result"
        ).json()
        self.assertEqual(ai_result["review_mode"], "ai_only")
        self.assertEqual(
            [(item["rule_id"], item["execution_method"]) for item in ai_result["rule_results"]],
            [("ENGINE-AI-001", "ai")],
        )
        ai_calls = fake_client.calls

        script_only = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "review_mode": "script_only",
                "materials": self.material_payload(),
            },
        )
        self.assertEqual(script_only.status_code, 202, script_only.text)
        self.assertEqual(script_only.json()["review_mode"], "script_only")
        self.assertEqual(script_only.json()["rule_count"], 1)
        self.wait_for_status(script_only.json()["task_id"], {"done"})
        script_result = self.client.get(
            f"/api/rule-engine/reviews/{script_only.json()['task_id']}/result"
        ).json()
        self.assertEqual(
            [(item["rule_id"], item["execution_method"]) for item in script_result["rule_results"]],
            [("ENGINE-SCRIPT-001", "script")],
        )
        self.assertEqual(fake_client.calls, ai_calls)

        all_mode = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "materials": self.material_payload()},
        )
        self.assertEqual(all_mode.status_code, 202, all_mode.text)
        self.assertEqual(all_mode.json()["review_mode"], "all")
        self.assertEqual(all_mode.json()["rule_count"], 2)
        self.wait_for_status(all_mode.json()["task_id"], {"done"})

    def test_script_only_never_uses_ai_fallback(self):
        invalid_script = self.script_rule_payload()
        invalid_script.update(
            {
                "rule_id": "ENGINE-SCRIPT-FALLBACK",
                "rule_name": "缺少枚举参数",
                "operator": "enum",
                "script_params": {},
            }
        )
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=invalid_script).status_code,
            200,
        )
        fake_client = FakeClient()
        TASK_MANAGER.client_override = fake_client
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "review_mode": "script_only",
                "materials": self.material_payload(),
            },
        )
        self.assertEqual(created.status_code, 202, created.text)
        final = self.wait_for_status(created.json()["task_id"], {"partial_failed"})
        self.assertEqual(final["status_counts"]["error"], 1)
        result = self.client.get(
            f"/api/rule-engine/reviews/{created.json()['task_id']}/result"
        ).json()
        self.assertEqual(result["failed_rule_ids"], ["ENGINE-SCRIPT-FALLBACK"])
        self.assertEqual(result["rule_results"][0]["execution_method"], "script")
        self.assertIn("不启用AI兜底", result["rule_results"][0]["error"])
        self.assertEqual(fake_client.calls, 0)

    def test_review_mode_validation_and_empty_mode_rejection(self):
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        invalid = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "review_mode": "unknown",
                "materials": self.material_payload(),
            },
        )
        self.assertEqual(invalid.status_code, 422)
        no_ai = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "review_mode": "ai_only",
                "materials": self.material_payload(),
            },
        )
        self.assertEqual(no_ai.status_code, 409)
        self.assertIn("没有启用AI规则", no_ai.json()["detail"])

    def test_startup_marks_running_tasks_interrupted(self):
        self.assertEqual(self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code, 200)
        snapshot_id = "snapshot-interrupted"
        task_id = "task-interrupted"
        from backend.services.review_engine import create_snapshot

        snapshot = create_snapshot("pre_registration").model_copy(update={"snapshot_id": snapshot_id})
        database.create_task(task_id, snapshot, [])
        database.set_task_status(task_id, "running")
        self.assertEqual(database.mark_running_interrupted(), 1)
        self.assertEqual(database.get_task_row(task_id)["status"], "interrupted")

    def test_stored_material_ids_create_review_and_validate_source(self):
        self.assertEqual(self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code, 200)
        uploaded = self.client.post(
            "/api/rule-engine/materials",
            data={"process": "pre_registration"},
            files={
                "file": (
                    "预登记申报模板.json",
                    '{"表":{"A":"10"}}'.encode("utf-8"),
                    "application/json",
                )
            },
        )
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        file_id = uploaded.json()["file_id"]

        created = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "file_ids": [file_id]},
        )
        self.assertEqual(created.status_code, 202, created.text)
        final = self.wait_for_status(created.json()["task_id"], {"done"})
        self.assertEqual(final["status_counts"]["passed"], 1)

        missing = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "file_ids": ["000000000000"]},
        )
        self.assertEqual(missing.status_code, 404)
        mismatch = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "initial", "file_ids": [file_id]},
        )
        self.assertEqual(mismatch.status_code, 409)
        duplicate = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "file_ids": [file_id, file_id]},
        )
        self.assertEqual(duplicate.status_code, 422)

        failed_upload = self.client.post(
            "/api/rule-engine/materials",
            data={"process": "pre_registration"},
            files={"file": ("损坏模板.json", b"invalid-json", "application/json")},
        )
        self.assertEqual(failed_upload.json()["parse_status"], "解析失败")
        failed_review = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "file_ids": [failed_upload.json()["file_id"]]},
        )
        self.assertEqual(failed_review.status_code, 409)

    def test_actual_registration_export_runs_through_review_api(self):
        rule = self.script_rule_payload()
        rule.update(
            {
                "rule_id": "ENGINE-ACTUAL-001",
                "rule_name": "实际申报模板产品名称必填",
                "table_name": "1.产品基本信息",
                "field_path": "1.产品基本信息.信托产品全称",
            }
        )
        self.assertEqual(self.client.post("/api/rule-library/rules", json=rule).status_code, 200)
        uploaded = self.client.post(
            "/api/rule-engine/materials",
            data={"process": "pre_registration"},
            files={
                "file": (
                    "新预登记.json",
                    (PROJECT_ROOT / "申请模版json样例" / "新预登记.json").read_bytes(),
                    "application/json",
                )
            },
        )
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        self.assertEqual(uploaded.json()["material_type"], "申报模板")
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "file_ids": [uploaded.json()["file_id"]],
            },
        )
        self.assertEqual(created.status_code, 202, created.text)
        final = self.wait_for_status(created.json()["task_id"], {"done"})
        self.assertEqual(final["status_counts"]["passed"], 1)

    def test_case_disposition_report_and_rerun_workflow(self):
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "review_mode": "script_only",
                "materials": self.material_payload(""),
                "case_metadata": {
                    "product_code": "CASE-001",
                    "product_name": "案件闭环测试产品",
                    "institution_name": "测试信托公司",
                },
            },
        )
        self.assertEqual(created.status_code, 202, created.text)
        task_id = created.json()["task_id"]
        case_id = created.json()["case_id"]
        self.wait_for_status(task_id, {"done"})

        cases = self.client.get(
            "/api/rule-engine/cases", params={"keyword": "CASE-001", "page_size": 10}
        )
        self.assertEqual(cases.status_code, 200, cases.text)
        self.assertEqual(cases.json()["total"], 1)
        self.assertEqual(cases.json()["items"][0]["workflow_status"], "pending_review")
        self.assertEqual(cases.json()["items"][0]["rule_count"], 1)
        self.assertEqual(cases.json()["items"][0]["completed_rule_count"], 1)
        case_item = cases.json()["items"][0]
        self.assertIsNotNone(case_item["ai_review_duration_seconds"])
        self.assertAlmostEqual(
            case_item["ai_review_duration_seconds"],
            case_item["finished_at"] - case_item["task_created_at"],
            places=6,
        )
        detail = self.client.get(f"/api/rule-engine/cases/{case_id}").json()
        self.assertEqual(
            detail["ai_review_duration_seconds"], case_item["ai_review_duration_seconds"]
        )
        self.assertEqual(detail["latest_materials"][0]["material_name"], "预登记申报模板.json")

        result = self.client.get(f"/api/rule-engine/reviews/{task_id}/result").json()
        self.assertEqual(len(result["issues"]), 1)
        issue_id = result["issues"][0]["issue_id"]
        disposition_url = (
            f"/api/rule-engine/cases/{case_id}/runs/{task_id}/issues/{issue_id}/disposition"
        )
        self.assertEqual(
            self.client.put(
                disposition_url,
                json={"status": "adopted", "comment": "确认问题", "expected_version": 0},
            ).status_code,
            400,
        )
        saved = self.client.put(
            disposition_url,
            headers={"X-Reviewer-Name": quote("测试审查员")},
            json={"status": "adopted", "comment": "确认问题", "expected_version": 0},
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["version"], 1)
        missing_reason = self.client.put(
            disposition_url,
            headers={"X-Reviewer-Name": quote("测试审查员")},
            json={"status": "ignored", "comment": "", "expected_version": 1},
        )
        self.assertEqual(missing_reason.status_code, 200)
        self.assertEqual(missing_reason.json()["version"], 2)
        stale = self.client.put(
            disposition_url,
            headers={"X-Reviewer-Name": quote("测试审查员")},
            json={"status": "ignored", "comment": "修改", "expected_version": 0},
        )
        self.assertEqual(stale.status_code, 409)

        manual = self.client.post(
            f"/api/rule-engine/cases/{case_id}/runs/{task_id}/manual-issues",
            headers={"X-Reviewer-Name": quote("测试审查员")},
            json={
                "risk_level": "低风险",
                "review_dimension": "文本语义合规",
                "summary": "人工补充问题",
                "evidence": [{"material_name": "申请书", "location": "第1页", "value": "示例"}],
            },
        )
        self.assertEqual(manual.status_code, 200, manual.text)
        completed = self.client.post(
            f"/api/rule-engine/cases/{case_id}/runs/{task_id}/complete",
            headers={"X-Reviewer-Name": quote("测试审查员")},
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        report_id = completed.json()["report_id"]
        self.assertEqual(completed.json()["report"]["statistics"]["issue_count"], 2)
        pdf = self.client.get(
            f"/api/rule-engine/cases/{case_id}/reports/{report_id}/pdf"
        )
        self.assertEqual(pdf.status_code, 200, pdf.text)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        self.assertIn("filename*=UTF-8''", pdf.headers["content-disposition"])
        with fitz.open(stream=pdf.content, filetype="pdf") as document:
            pdf_text = "".join(page.get_text() for page in document)
        self.assertIn("信托产品登记审核报告", pdf_text)
        self.assertIn("案件闭环测试产品", pdf_text)
        self.assertIn("AI提示数", pdf_text)
        self.assertIn("人工确认问题数", pdf_text)
        self.assertGreaterEqual(pdf_text.count("1项"), 2)
        self.assertIn("本次AI审核共提示1项疑点", pdf_text)
        self.assertIn("确认1项问题", pdf_text)
        self.assertIn("人工确认问题", pdf_text)
        self.assertIn("未采纳的AI提示", pdf_text)
        html = self.client.get(
            "/api/rule-engine/reports/"
            f"{completed.json()['logical_report_id']}/versions/{report_id}/html"
        )
        self.assertEqual(html.status_code, 200, html.text)
        self.assertIn("AI提示", html.text)
        self.assertIn("本次AI审核共提示1项疑点", html.text)
        self.assertIn("确认1项问题", html.text)
        self.assertIn("人工确认问题（1）", html.text)
        self.assertIn("未采纳的AI提示（1）", html.text)
        self.assertNotIn("<h2>问题清单</h2>", html.text)
        immutable = self.client.put(
            disposition_url,
            headers={"X-Reviewer-Name": quote("测试审查员")},
            json={"status": "ignored", "comment": "复核后忽略", "expected_version": 2},
        )
        self.assertEqual(immutable.status_code, 409)

        rerun = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "review_mode": "script_only",
                "case_id": case_id,
                "materials": self.material_payload("10"),
            },
        )
        self.assertEqual(rerun.status_code, 202, rerun.text)
        self.wait_for_status(rerun.json()["task_id"], {"done"})
        runs = self.client.get(f"/api/rule-engine/cases/{case_id}/runs").json()
        self.assertEqual([item["run_no"] for item in runs], [2, 1])
        self.assertTrue(all(item["ai_review_duration_seconds"] is not None for item in runs))
        self.assertEqual(len(self.client.get(f"/api/rule-engine/cases/{case_id}/reports").json()), 1)

        self.assertEqual(self.client.delete(f"/api/rule-engine/cases/{case_id}").status_code, 400)
        deleted = self.client.delete(
            f"/api/rule-engine/cases/{case_id}",
            headers={"X-Reviewer-Name": quote("测试审查员")},
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["deleted_count"], 1)
        self.assertEqual(self.client.get(f"/api/rule-engine/cases/{case_id}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/rule-engine/reviews/{task_id}").status_code, 404)
        self.assertEqual(
            self.client.get(f"/api/rule-engine/reviews/{rerun.json()['task_id']}").status_code,
            404,
        )

    def test_incomplete_run_can_complete_without_acknowledgement(self):
        invalid = self.script_rule_payload()
        invalid.update({"operator": "enum", "script_params": {}})
        self.assertEqual(self.client.post("/api/rule-library/rules", json=invalid).status_code, 200)
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "review_mode": "script_only",
                "materials": self.material_payload(),
            },
        ).json()
        self.wait_for_status(created["task_id"], {"partial_failed"})
        complete_url = (
            f"/api/rule-engine/cases/{created['case_id']}/runs/{created['task_id']}/complete"
        )
        completed = self.client.post(
            complete_url, headers={"X-Reviewer-Name": quote("测试审查员")}
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        self.assertEqual(completed.json()["report"]["statistics"]["incomplete_count"], 1)
        self.assertEqual(
            completed.json()["report"]["comments"]["incomplete_acknowledgement"], ""
        )

    def test_report_center_draft_publish_supersede_void_and_delete(self):
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "review_mode": "script_only",
                "materials": self.material_payload("10"),
                "case_metadata": {"product_name": "报告中心测试产品"},
            },
        ).json()
        self.wait_for_status(created["task_id"], {"done"})
        headers = {"X-Reviewer-Name": quote("报告审查员")}
        generated = self.client.post(
            "/api/rule-engine/reports/generate",
            headers=headers,
            json={"case_id": created["case_id"], "task_id": created["task_id"]},
        )
        self.assertEqual(generated.status_code, 200, generated.text)
        first = generated.json()
        self.assertEqual(self.wait_for_report_job(first["job_id"])["status"], "succeeded")
        published = self.client.post(
            f"/api/rule-engine/reports/{first['report_id']}/versions/{first['report_version_id']}/publish",
            headers=headers,
        )
        self.assertEqual(published.status_code, 200, published.text)
        self.assertEqual(published.json()["version_no"], 1)

        regenerated = self.client.post(
            f"/api/rule-engine/reports/{first['report_id']}/versions/{first['report_version_id']}/regenerate",
            headers=headers,
        ).json()
        self.wait_for_report_job(regenerated["job_id"])
        second = self.client.post(
            f"/api/rule-engine/reports/{first['report_id']}/versions/{regenerated['report_version_id']}/publish",
            headers=headers,
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["version_no"], 2)
        detail = self.client.get(f"/api/rule-engine/reports/{first['report_id']}").json()
        statuses = {item["report_version_id"]: item["status"] for item in detail["versions"]}
        self.assertEqual(statuses[first["report_version_id"]], "superseded")
        self.assertEqual(statuses[regenerated["report_version_id"]], "published")
        pdf = self.client.get(
            f"/api/rule-engine/reports/{first['report_id']}/versions/{regenerated['report_version_id']}/pdf"
        )
        self.assertEqual(pdf.status_code, 200, pdf.text)
        self.assertTrue(pdf.content.startswith(b"%PDF"))

        disposable = self.client.post(
            f"/api/rule-engine/reports/{first['report_id']}/versions/{regenerated['report_version_id']}/regenerate",
            headers=headers,
        ).json()
        self.wait_for_report_job(disposable["job_id"])
        deleted = self.client.delete(
            f"/api/rule-engine/reports/{first['report_id']}/versions/{disposable['report_version_id']}",
            headers=headers,
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)
        voided = self.client.post(
            f"/api/rule-engine/reports/{first['report_id']}/versions/{regenerated['report_version_id']}/void",
            headers=headers,
            json={"reason": "测试作废"},
        )
        self.assertEqual(voided.status_code, 200, voided.text)
        self.assertEqual(voided.json()["status"], "voided")

    def test_report_generation_invalid_issue_reference_uses_fallback(self):
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "review_mode": "script_only", "materials": self.material_payload("10")},
        ).json()
        self.wait_for_status(created["task_id"], {"done"})
        REPORT_MANAGER.client_override = InvalidReportClient()
        completed = self.client.post(
            f"/api/rule-engine/cases/{created['case_id']}/runs/{created['task_id']}/complete",
            headers={"X-Reviewer-Name": quote("测试审查员")},
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        self.assertEqual(completed.json()["generation_method"], "deterministic_fallback")
        center = self.client.get("/api/rule-engine/reports").json()["items"][0]
        job = self.client.get(f"/api/rule-engine/reports/jobs/{center['job_id']}").json()
        self.assertEqual(job["status"], "succeeded")
        self.assertIn("不存在或类型错误的ID", job["error"])
        self.assertEqual(len(job["generation_attempts"]), 2)
        self.assertTrue(all(item["validation_error"] for item in job["generation_attempts"]))
        self.assertIn("AI-0006", job["generation_attempts"][0]["response_text"])

    def test_report_generation_corrects_invalid_reference_once(self):
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "review_mode": "script_only", "materials": self.material_payload("10")},
        ).json()
        self.wait_for_status(created["task_id"], {"done"})
        correcting = CorrectingReportClient()
        REPORT_MANAGER.client_override = correcting
        completed = self.client.post(
            f"/api/rule-engine/cases/{created['case_id']}/runs/{created['task_id']}/complete",
            headers={"X-Reviewer-Name": quote("测试审查员")},
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        self.assertEqual(completed.json()["generation_method"], "deepseek_retry")
        center = self.client.get("/api/rule-engine/reports").json()["items"][0]
        job = self.client.get(f"/api/rule-engine/reports/jobs/{center['job_id']}").json()
        self.assertEqual(job["error"], "")
        self.assertEqual(job["input_tokens"], 22)
        self.assertEqual(job["output_tokens"], 11)
        self.assertEqual(len(job["generation_attempts"]), 2)
        self.assertIn("AI-0006", job["generation_attempts"][0]["validation_error"])
        self.assertEqual(job["generation_attempts"][1]["validation_error"], "")

    def test_report_context_separates_issue_and_rule_namespaces(self):
        snapshot = {
            "case": {}, "run": {}, "statistics": {}, "comments": {},
            "issues": [
                {"issue_id": "ISSUE-0001", "source": "ai", "disposition": {"status": "adopted"}},
                {"issue_id": "ISSUE-0002", "source": "ai", "disposition": {"status": "ignored"}},
                {"issue_id": "ISSUE-0003", "source": "ai", "disposition": {"status": "false_positive"}},
                {"issue_id": "ISSUE-0004", "source": "ai", "disposition": None},
                {"manual_issue_id": "MANUAL-001", "source": "manual", "disposition": {"status": "adopted"}},
            ],
            "incomplete_results": [
                {"rule_id": "TERM-FILE-AI-003", "status": "undetermined", "summary": "缺少材料"}
            ],
        }
        preview = build_report_context(snapshot, "preview")
        final = build_report_context(snapshot, "final")
        self.assertEqual(
            preview["allowed_issue_ids"], ["ISSUE-0001", "ISSUE-0004", "MANUAL-001"]
        )
        self.assertEqual(final["allowed_issue_ids"], ["ISSUE-0001", "MANUAL-001"])
        self.assertEqual(final["allowed_rule_ids"], ["TERM-FILE-AI-003"])
        self.assertEqual(final["excluded_issues"], {"ignored_count": 1, "false_positive_count": 1})
        self.assertEqual(
            preview["review_outcome"],
            {
                "ai_detected_count": 4,
                "adopted_ai_count": 1,
                "manual_issue_count": 1,
                "confirmed_issue_count": 2,
                "ignored_count": 1,
                "false_positive_count": 1,
                "pending_count": 1,
                "incomplete_count": 1,
            },
        )

    def test_metric_center_realtime_definitions_filters_and_review_timing(self):
        codes = [item.code for item in METRIC_DEFINITIONS]
        self.assertEqual(len(codes), len(set(codes)))
        definitions = self.client.get(
            "/api/rule-engine/metrics/definitions", params={"topic": "规则效能"}
        )
        self.assertEqual(definitions.status_code, 200, definitions.text)
        self.assertTrue(definitions.json()["items"])
        self.assertTrue(all(item["topic"] == "规则效能" for item in definitions.json()["items"]))

        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={
                "process": "pre_registration",
                "review_mode": "script_only",
                "materials": self.material_payload(""),
                "case_metadata": {
                    "institution_name": "指标测试信托公司",
                    "product_name": "指标测试产品",
                },
            },
        ).json()
        self.wait_for_status(created["task_id"], {"done"})
        result = self.client.get(
            f"/api/rule-engine/reviews/{created['task_id']}/result"
        ).json()
        issue_id = result["issues"][0]["issue_id"]

        before = self.client.get("/api/rule-engine/metrics/overview").json()
        before_metrics = {item["code"]: item for item in before["metrics"]}
        self.assertIsNone(before_metrics["review.adoption_rate"]["value"])
        disposition = self.client.put(
            f"/api/rule-engine/cases/{created['case_id']}/runs/{created['task_id']}"
            f"/issues/{issue_id}/disposition",
            headers={"X-Reviewer-Name": quote("指标审查员")},
            json={"status": "adopted", "comment": "", "expected_version": 0},
        )
        self.assertEqual(disposition.status_code, 200, disposition.text)
        started_at = database.get_case(created["case_id"])["review_started_at"]
        self.assertIsNotNone(started_at)
        self.client.put(
            f"/api/rule-engine/cases/{created['case_id']}/runs/{created['task_id']}/comments",
            headers={"X-Reviewer-Name": quote("指标审查员")},
            json={"custom_comment": "指标测试"},
        )
        self.assertEqual(database.get_case(created["case_id"])["review_started_at"], started_at)
        with sqlite3.connect(database.DB_PATH) as connection:
            connection.execute(
                "UPDATE review_cases SET review_started_at=NULL WHERE case_id=?",
                (created["case_id"],),
            )
        database.init_db()
        self.assertAlmostEqual(
            database.get_case(created["case_id"])["review_started_at"],
            disposition.json()["created_at"],
            places=3,
        )

        completed = self.client.post(
            f"/api/rule-engine/cases/{created['case_id']}/runs/{created['task_id']}/complete",
            headers={"X-Reviewer-Name": quote("指标审查员")},
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        report_state = database.get_case_report_state(created["case_id"])
        self.assertEqual(report_state["job_status"], "succeeded")

        overview = self.client.get(
            "/api/rule-engine/metrics/overview",
            params={"process": "pre_registration", "institution_name": "指标测试信托公司"},
        )
        self.assertEqual(overview.status_code, 200, overview.text)
        metrics = {item["code"]: item for item in overview.json()["metrics"]}
        self.assertEqual(metrics["case.created_count"]["value"], 1)
        self.assertEqual(metrics["case.completed_count"]["value"], 1)
        self.assertEqual(metrics["case.completion_rate"]["value"], 100.0)
        self.assertEqual(metrics["review.ai_issue_count"]["value"], 1)
        self.assertEqual(metrics["review.confirmed_issue_count"]["value"], 1)
        self.assertEqual(metrics["review.adoption_rate"]["value"], 100.0)
        self.assertEqual(metrics["review.human_duration_avg"]["sample_count"], 1)

        rules = self.client.get(
            "/api/rule-engine/metrics/rules",
            params={"keyword": "A字段", "sort_by": "rule.hit_rate", "sort_order": "desc"},
        )
        self.assertEqual(rules.status_code, 200, rules.text)
        self.assertEqual(rules.json()["total"], 1)
        self.assertEqual(rules.json()["items"][0]["metrics"]["rule.hit_rate"], 100.0)
        self.assertEqual(rules.json()["items"][0]["metrics"]["rule.adoption_rate"], 100.0)

        reports = self.client.get("/api/rule-engine/metrics/reports").json()
        report_metrics = {item["code"]: item for item in reports["metrics"]}
        self.assertEqual(report_metrics["report.generated_count"]["value"], 1)
        self.assertEqual(report_metrics["report.generation_success_rate"]["value"], 100.0)

        trends = self.client.get(
            "/api/rule-engine/metrics/trends",
            params={"metric_codes": "case.created_count,review.adoption_rate"},
        )
        self.assertEqual(trends.status_code, 200, trends.text)
        self.assertEqual(len(trends.json()["series"]), 2)
        self.assertEqual(trends.json()["series"][0]["points"][-1]["value"], 1)

        empty = self.client.get(
            "/api/rule-engine/metrics/overview", params={"reviewer": "不存在的审查员"}
        ).json()
        empty_metrics = {item["code"]: item for item in empty["metrics"]}
        self.assertIsNone(empty_metrics["case.completion_rate"]["value"])
        invalid = self.client.get(
            "/api/rule-engine/metrics/overview",
            params={"date_from": "2025-01-01", "date_to": "2026-12-31"},
        )
        self.assertEqual(invalid.status_code, 400)

    def test_legacy_report_migration_is_idempotent(self):
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "review_mode": "script_only", "materials": self.material_payload("10")},
        ).json()
        self.wait_for_status(created["task_id"], {"done"})
        report = build_report(created["case_id"], created["task_id"])
        with sqlite3.connect(database.DB_PATH) as connection:
            connection.execute(
                "INSERT INTO review_reports VALUES(?,?,?,?,?,?,?)",
                ("legacy-version", created["case_id"], created["task_id"], 1, json.dumps(report, ensure_ascii=False), "历史审查员", time.time()),
            )
        database.init_db()
        database.init_db()
        migrated = database.list_reports(created["case_id"])
        self.assertEqual(len(migrated), 1)
        self.assertEqual(migrated[0]["report_id"], "legacy-version")
        self.assertEqual(migrated[0]["generation_method"], "legacy_fixed_template")
        with sqlite3.connect(database.DB_PATH) as connection:
            snapshot_count = connection.execute(
                "SELECT COUNT(*) FROM report_data_snapshots WHERE source_task_id=?",
                (created["task_id"],),
            ).fetchone()[0]
        self.assertEqual(snapshot_count, 1)

    def test_completion_transaction_rolls_back_when_disposition_missing(self):
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "review_mode": "script_only", "materials": self.material_payload("")},
        ).json()
        self.wait_for_status(created["task_id"], {"done"})
        snapshot = build_report(created["case_id"], created["task_id"])
        with self.assertRaisesRegex(RuntimeError, "AI问题未处置"):
            database.complete_case_with_report_job(
                created["case_id"], created["task_id"], snapshot, "事务测试员"
            )
        case = database.get_case(created["case_id"])
        self.assertEqual(case["workflow_status"], "pending_review")
        self.assertFalse(database.has_final_report_snapshot(created["task_id"]))
        self.assertEqual(database.list_report_center()["total"], 0)

    def test_report_job_restart_recovery_requeues_running_job(self):
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        created = self.client.post(
            "/api/rule-engine/reviews",
            json={"process": "pre_registration", "review_mode": "script_only", "materials": self.material_payload("10")},
        ).json()
        self.wait_for_status(created["task_id"], {"done"})
        draft = database.create_draft_report_job(
            created["case_id"], created["task_id"],
            build_report(created["case_id"], created["task_id"]), "恢复测试员",
        )
        claimed = database.claim_report_job(draft["job_id"], {"prompt_version": "test"})
        self.assertIsNotNone(claimed)
        self.assertEqual(database.get_report_job(draft["job_id"])["status"], "running")
        self.assertEqual(database.requeue_running_report_jobs(), 1)
        self.assertEqual(database.get_report_job(draft["job_id"])["status"], "pending")
        self.assertIn(draft["job_id"], database.list_pending_report_job_ids())

    def test_batch_delete_cases_and_reject_active_case(self):
        self.assertEqual(
            self.client.post("/api/rule-library/rules", json=self.script_rule_payload()).status_code,
            200,
        )
        created_cases = []
        for value in ("10", "20"):
            created = self.client.post(
                "/api/rule-engine/reviews",
                json={
                    "process": "pre_registration",
                    "review_mode": "script_only",
                    "materials": self.material_payload(value),
                },
            ).json()
            self.wait_for_status(created["task_id"], {"done"})
            created_cases.append(created)

        database.set_task_status(created_cases[0]["task_id"], "running")
        blocked = self.client.post(
            "/api/rule-engine/cases/batch-delete",
            headers={"X-Reviewer-Name": quote("测试审查员")},
            json={"case_ids": [item["case_id"] for item in created_cases]},
        )
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertEqual(
            self.client.get(f"/api/rule-engine/cases/{created_cases[1]['case_id']}").status_code,
            200,
        )

        database.set_task_status(created_cases[0]["task_id"], "done")
        deleted = self.client.post(
            "/api/rule-engine/cases/batch-delete",
            headers={"X-Reviewer-Name": quote("测试审查员")},
            json={"case_ids": [item["case_id"] for item in created_cases] + ["missing-case"]},
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json(), {"deleted_count": 2, "requested_count": 3})
        self.assertEqual(self.client.get("/api/rule-engine/cases").json()["total"], 0)


if __name__ == "__main__":
    unittest.main()
