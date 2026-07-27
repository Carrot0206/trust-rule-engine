from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient
import fitz

from backend.app import app
from backend.services import material_store, rule_library
from backend.services.review_engine import TASK_MANAGER
from backend.storage import database
from backend.tests.test_ai_executor import FakeClient


PROJECT_ROOT = Path(__file__).resolve().parents[3]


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
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

    def tearDown(self):
        TASK_MANAGER.client_override = None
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
        detail = self.client.get(f"/api/rule-engine/cases/{case_id}").json()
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
