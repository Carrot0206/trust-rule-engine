from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..models.schemas import BatchLog, ExtractedMaterial, Issue, RuleExecutionResult, RuleSnapshot


DB_PATH = Path(
    os.getenv(
        "RULE_ENGINE_DB_FILE",
        Path(__file__).resolve().parent.parent / "data" / "rule_engine.db",
    )
)
AI_TRACE_RETENTION_DAYS = int(os.getenv("AI_TRACE_RETENTION_DAYS", "7"))
_LOCK = threading.RLock()


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def init_db() -> None:
    with _LOCK, _connect() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS snapshots (
                snapshot_id TEXT PRIMARY KEY,
                process TEXT NOT NULL,
                review_mode TEXT NOT NULL DEFAULT 'all',
                sha256 TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                model_config_json TEXT NOT NULL,
                rules_json TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                process TEXT NOT NULL,
                snapshot_id TEXT NOT NULL,
                status TEXT NOT NULL,
                materials_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                started_at REAL,
                finished_at REAL,
                error TEXT NOT NULL DEFAULT '',
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY(snapshot_id) REFERENCES snapshots(snapshot_id)
            );
            CREATE TABLE IF NOT EXISTS rule_results (
                task_id TEXT NOT NULL,
                rule_id TEXT NOT NULL,
                status TEXT NOT NULL,
                execution_method TEXT NOT NULL,
                result_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY(task_id, rule_id),
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS issues (
                task_id TEXT NOT NULL,
                issue_id TEXT NOT NULL,
                rule_id TEXT NOT NULL,
                issue_json TEXT NOT NULL,
                PRIMARY KEY(task_id, issue_id),
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS batches (
                task_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                status TEXT NOT NULL,
                execution_method TEXT NOT NULL,
                rule_ids_json TEXT NOT NULL,
                request_json TEXT NOT NULL,
                log_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY(task_id, batch_id),
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS ai_traces (
                task_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                request_json TEXT NOT NULL,
                response_text TEXT NOT NULL,
                response_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY(task_id, batch_id),
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                data_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS review_cases (
                case_id TEXT PRIMARY KEY,
                process TEXT NOT NULL,
                latest_task_id TEXT,
                product_code TEXT NOT NULL DEFAULT '',
                product_name TEXT NOT NULL DEFAULT '',
                institution_code TEXT NOT NULL DEFAULT '',
                institution_name TEXT NOT NULL DEFAULT '',
                submission_no TEXT NOT NULL DEFAULT '',
                workflow_status TEXT NOT NULL DEFAULT 'ai_reviewing',
                overall_risk TEXT NOT NULL DEFAULT '',
                issue_count INTEGER NOT NULL DEFAULT 0,
                disposed_count INTEGER NOT NULL DEFAULT 0,
                reviewer TEXT NOT NULL DEFAULT '',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                review_started_at REAL,
                closed_at REAL,
                FOREIGN KEY(latest_task_id) REFERENCES tasks(task_id)
            );
            CREATE TABLE IF NOT EXISTS case_runs (
                case_id TEXT NOT NULL,
                task_id TEXT NOT NULL UNIQUE,
                run_no INTEGER NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY(case_id, run_no),
                FOREIGN KEY(case_id) REFERENCES review_cases(case_id) ON DELETE CASCADE,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS issue_dispositions (
                disposition_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                issue_id TEXT NOT NULL,
                status TEXT NOT NULL,
                comment TEXT NOT NULL DEFAULT '',
                reviewer TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                UNIQUE(task_id, issue_id),
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS disposition_history (
                history_id TEXT PRIMARY KEY,
                disposition_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                issue_id TEXT NOT NULL,
                action TEXT NOT NULL,
                before_json TEXT NOT NULL DEFAULT '{}',
                after_json TEXT NOT NULL DEFAULT '{}',
                reason TEXT NOT NULL DEFAULT '',
                operator TEXT NOT NULL,
                created_at REAL NOT NULL,
                FOREIGN KEY(disposition_id) REFERENCES issue_dispositions(disposition_id) ON DELETE CASCADE,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS manual_issues (
                manual_issue_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                risk_level TEXT NOT NULL,
                review_dimension TEXT NOT NULL,
                summary TEXT NOT NULL,
                evidence_json TEXT NOT NULL DEFAULT '[]',
                basis_text TEXT NOT NULL DEFAULT '',
                suggestion TEXT NOT NULL DEFAULT '',
                creator TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS review_comments (
                task_id TEXT PRIMARY KEY,
                standard_comment TEXT NOT NULL DEFAULT '',
                custom_comment TEXT NOT NULL DEFAULT '',
                incomplete_acknowledgement TEXT NOT NULL DEFAULT '',
                reviewer TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS review_reports (
                report_id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL,
                task_id TEXT NOT NULL UNIQUE,
                report_version INTEGER NOT NULL,
                report_json TEXT NOT NULL,
                generated_by TEXT NOT NULL,
                generated_at REAL NOT NULL,
                UNIQUE(case_id, report_version),
                FOREIGN KEY(case_id) REFERENCES review_cases(case_id) ON DELETE CASCADE,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS report_data_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL,
                source_task_id TEXT NOT NULL,
                snapshot_kind TEXT NOT NULL,
                snapshot_schema_version TEXT NOT NULL,
                snapshot_json TEXT NOT NULL,
                snapshot_sha256 TEXT NOT NULL,
                conclusion_source TEXT NOT NULL DEFAULT 'platform_review',
                created_by TEXT NOT NULL,
                created_at REAL NOT NULL,
                finalized_at REAL,
                UNIQUE(case_id,source_task_id,snapshot_kind,snapshot_sha256),
                FOREIGN KEY(case_id) REFERENCES review_cases(case_id) ON DELETE CASCADE,
                FOREIGN KEY(source_task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS reports (
                report_id TEXT PRIMARY KEY,
                report_type TEXT NOT NULL,
                subject_type TEXT NOT NULL,
                subject_id TEXT NOT NULL,
                case_id TEXT NOT NULL,
                current_published_version_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                UNIQUE(report_type,subject_type,subject_id),
                FOREIGN KEY(case_id) REFERENCES review_cases(case_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS report_versions (
                report_version_id TEXT PRIMARY KEY,
                report_id TEXT NOT NULL,
                snapshot_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                version_no INTEGER,
                status TEXT NOT NULL,
                deterministic_report_json TEXT NOT NULL DEFAULT '{}',
                ai_analysis_json TEXT NOT NULL DEFAULT '{}',
                final_report_json TEXT NOT NULL DEFAULT '{}',
                template_version TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                model_name TEXT NOT NULL DEFAULT '',
                generation_method TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                created_at REAL NOT NULL,
                published_at REAL,
                superseded_at REAL,
                voided_at REAL,
                voided_by TEXT NOT NULL DEFAULT '',
                void_reason TEXT NOT NULL DEFAULT '',
                UNIQUE(report_id,version_no),
                FOREIGN KEY(report_id) REFERENCES reports(report_id) ON DELETE CASCADE,
                FOREIGN KEY(snapshot_id) REFERENCES report_data_snapshots(snapshot_id),
                FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS report_generation_jobs (
                job_id TEXT PRIMARY KEY,
                report_version_id TEXT NOT NULL,
                status TEXT NOT NULL,
                trigger_type TEXT NOT NULL,
                auto_publish INTEGER NOT NULL DEFAULT 0,
                attempt_count INTEGER NOT NULL DEFAULT 0,
                request_json TEXT NOT NULL DEFAULT '{}',
                response_json TEXT NOT NULL DEFAULT '{}',
                error TEXT NOT NULL DEFAULT '',
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                started_at REAL,
                finished_at REAL,
                FOREIGN KEY(report_version_id) REFERENCES report_versions(report_version_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS report_generation_attempts (
                attempt_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                attempt_no INTEGER NOT NULL,
                prompt_version TEXT NOT NULL,
                request_json TEXT NOT NULL DEFAULT '{}',
                response_text TEXT NOT NULL DEFAULT '',
                parsed_json TEXT NOT NULL DEFAULT '{}',
                validation_error TEXT NOT NULL DEFAULT '',
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                UNIQUE(job_id,attempt_no),
                FOREIGN KEY(job_id) REFERENCES report_generation_jobs(job_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS report_access_logs (
                log_id TEXT PRIMARY KEY,
                report_id TEXT NOT NULL,
                report_version_id TEXT,
                action TEXT NOT NULL,
                operator TEXT NOT NULL,
                detail_json TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL,
                FOREIGN KEY(report_id) REFERENCES reports(report_id) ON DELETE CASCADE,
                FOREIGN KEY(report_version_id) REFERENCES report_versions(report_version_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS report_templates (
                template_id TEXT PRIMARY KEY,
                template_code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                report_type TEXT NOT NULL,
                process TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created_by TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                archived_at REAL
            );
            CREATE TABLE IF NOT EXISTS report_template_versions (
                template_version_id TEXT PRIMARY KEY,
                template_id TEXT NOT NULL,
                version_no INTEGER,
                status TEXT NOT NULL,
                schema_version TEXT NOT NULL,
                definition_json TEXT NOT NULL,
                lock_version INTEGER NOT NULL DEFAULT 1,
                created_by TEXT NOT NULL,
                created_at REAL NOT NULL,
                published_at REAL,
                superseded_at REAL,
                UNIQUE(template_id,version_no),
                FOREIGN KEY(template_id) REFERENCES report_templates(template_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS report_template_defaults (
                report_type TEXT NOT NULL,
                process TEXT NOT NULL,
                template_version_id TEXT NOT NULL,
                updated_by TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY(report_type,process),
                FOREIGN KEY(template_version_id) REFERENCES report_template_versions(template_version_id)
            );
            CREATE TABLE IF NOT EXISTS report_render_contexts (
                render_context_id TEXT PRIMARY KEY,
                snapshot_id TEXT NOT NULL,
                template_version_id TEXT NOT NULL,
                variable_schema_version TEXT NOT NULL,
                variables_json TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                context_sha256 TEXT NOT NULL,
                created_at REAL NOT NULL,
                UNIQUE(snapshot_id,template_version_id,context_sha256),
                FOREIGN KEY(snapshot_id) REFERENCES report_data_snapshots(snapshot_id),
                FOREIGN KEY(template_version_id) REFERENCES report_template_versions(template_version_id)
            );
            CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, event_id);
            CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
            CREATE INDEX IF NOT EXISTS idx_cases_updated ON review_cases(updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_cases_filters ON review_cases(process, workflow_status, overall_risk);
            CREATE INDEX IF NOT EXISTS idx_runs_case ON case_runs(case_id, run_no DESC);
            CREATE INDEX IF NOT EXISTS idx_dispositions_task ON issue_dispositions(task_id);
            CREATE INDEX IF NOT EXISTS idx_history_task ON disposition_history(task_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_report_snapshots_case ON report_data_snapshots(case_id,source_task_id,created_at);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_report_final_snapshot_task
                ON report_data_snapshots(source_task_id) WHERE snapshot_kind='final';
            CREATE INDEX IF NOT EXISTS idx_reports_case ON reports(case_id,updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_report_versions_report ON report_versions(report_id,created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_report_versions_task ON report_versions(task_id,created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_report_jobs_status ON report_generation_jobs(status,created_at);
            CREATE INDEX IF NOT EXISTS idx_report_attempts_job ON report_generation_attempts(job_id,attempt_no);
            CREATE INDEX IF NOT EXISTS idx_report_access_version ON report_access_logs(report_version_id,created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_report_templates_process
                ON report_templates(report_type,process,status,updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_template_versions_template
                ON report_template_versions(template_id,created_at DESC);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_template_single_draft
                ON report_template_versions(template_id) WHERE status='draft';
            CREATE INDEX IF NOT EXISTS idx_render_context_snapshot
                ON report_render_contexts(snapshot_id,template_version_id);
            """
        )
        snapshot_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(snapshots)").fetchall()
        }
        if "review_mode" not in snapshot_columns:
            connection.execute(
                "ALTER TABLE snapshots ADD COLUMN review_mode TEXT NOT NULL DEFAULT 'all'"
            )
        case_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(review_cases)").fetchall()
        }
        if "review_started_at" not in case_columns:
            connection.execute("ALTER TABLE review_cases ADD COLUMN review_started_at REAL")
        report_version_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(report_versions)").fetchall()
        }
        if "template_version_id" not in report_version_columns:
            connection.execute("ALTER TABLE report_versions ADD COLUMN template_version_id TEXT")
        if "render_context_id" not in report_version_columns:
            connection.execute("ALTER TABLE report_versions ADD COLUMN render_context_id TEXT")
        _backfill_review_cases(connection)
        _backfill_report_center(connection)
        _backfill_review_started_at(connection)
        _seed_default_report_templates(connection)
        connection.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_cases_created ON review_cases(created_at);
            CREATE INDEX IF NOT EXISTS idx_cases_institution ON review_cases(institution_name);
            CREATE INDEX IF NOT EXISTS idx_cases_reviewer ON review_cases(reviewer);
            CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at);
            CREATE INDEX IF NOT EXISTS idx_rule_results_rule_status
                ON rule_results(rule_id,status);
            CREATE INDEX IF NOT EXISTS idx_dispositions_status ON issue_dispositions(status);
            CREATE INDEX IF NOT EXISTS idx_report_jobs_created
                ON report_generation_jobs(created_at,status);
            CREATE INDEX IF NOT EXISTS idx_report_access_action_created
                ON report_access_logs(action,created_at);
            """
        )


@contextmanager
def read_connection():
    """Expose a locked read connection for cross-table analytical services."""
    with _LOCK, _connect() as connection:
        yield connection


@contextmanager
def write_connection(*, immediate: bool = False):
    with _LOCK, _connect() as connection:
        if immediate:
            connection.execute("BEGIN IMMEDIATE")
        yield connection


def _metadata_from_materials(materials: list[ExtractedMaterial], task_id: str) -> dict[str, str]:
    candidates = {
        "product_code": ("信托登记系统产品编码", "信托产品编码", "产品编码", "申请编号"),
        "product_name": ("信托产品全称", "信托产品名称", "产品名称"),
        "institution_code": ("信托机构编码", "信托公司编码", "机构编码"),
        "institution_name": ("信托机构名称", "信托公司名称", "受托人名称"),
        "submission_no": ("申请编号", "申报编号", "业务编号"),
    }
    output = {key: "" for key in candidates}
    for material in materials:
        for segment in material.segments:
            label = segment.location.rsplit(".", 1)[-1]
            for key, names in candidates.items():
                if not output[key] and any(label == name or label.endswith(name) for name in names):
                    output[key] = segment.text.strip()
    output["product_name"] = output["product_name"] or next(
        (material.material_name for material in materials if material.material_type == "申报模板"),
        f"审核任务 {task_id[:8]}",
    )
    output["product_code"] = output["product_code"] or output["submission_no"] or task_id[:12]
    return output


def _workflow_status(task_status: str) -> str:
    if task_status in {"queued", "running"}:
        return "ai_reviewing"
    if task_status in {"done", "partial_failed"}:
        return "pending_review"
    return "execution_abnormal"


def _backfill_review_cases(connection: sqlite3.Connection) -> None:
    rows = connection.execute(
        """SELECT tasks.* FROM tasks
        LEFT JOIN case_runs ON case_runs.task_id=tasks.task_id
        WHERE case_runs.task_id IS NULL ORDER BY tasks.created_at"""
    ).fetchall()
    for row in rows:
        task_id = row["task_id"]
        case_id = f"case-{task_id}"
        materials = [
            ExtractedMaterial.model_validate(item)
            for item in json.loads(row["materials_json"] or "[]")
        ]
        metadata = _metadata_from_materials(materials, task_id)
        connection.execute(
            """INSERT OR IGNORE INTO review_cases(
                case_id,process,latest_task_id,product_code,product_name,institution_code,
                institution_name,submission_no,workflow_status,metadata_json,created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                case_id,
                row["process"],
                task_id,
                metadata["product_code"],
                metadata["product_name"],
                metadata["institution_code"],
                metadata["institution_name"],
                metadata["submission_no"],
                _workflow_status(row["status"]),
                "{}",
                row["created_at"],
                row["finished_at"] or row["created_at"],
            ),
        )
        connection.execute(
            "INSERT OR IGNORE INTO case_runs(case_id,task_id,run_no,created_at) VALUES(?,?,1,?)",
            (case_id, task_id, row["created_at"]),
        )


def _backfill_review_started_at(connection: sqlite3.Connection) -> None:
    connection.execute(
        """UPDATE review_cases SET review_started_at=(
            SELECT MIN(activity_at) FROM (
                SELECT dh.created_at AS activity_at FROM disposition_history dh
                JOIN case_runs cr ON cr.task_id=dh.task_id
                WHERE cr.case_id=review_cases.case_id
                UNION ALL
                SELECT mi.created_at FROM manual_issues mi
                JOIN case_runs cr ON cr.task_id=mi.task_id
                WHERE cr.case_id=review_cases.case_id
                UNION ALL
                SELECT rc.updated_at FROM review_comments rc
                JOIN case_runs cr ON cr.task_id=rc.task_id
                WHERE cr.case_id=review_cases.case_id
            )
        ) WHERE review_started_at IS NULL"""
    )


def _seed_default_report_templates(connection: sqlite3.Connection) -> None:
    from ..services.report_template_service import seed_default_templates

    seed_default_templates(connection)


def _mark_review_started(connection: sqlite3.Connection, task_id: str, at: float) -> None:
    connection.execute(
        """UPDATE review_cases SET review_started_at=COALESCE(review_started_at, ?)
        WHERE case_id=(SELECT case_id FROM case_runs WHERE task_id=?)""",
        (at, task_id),
    )


def _canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _backfill_report_center(connection: sqlite3.Connection) -> None:
    """Import immutable legacy reports into the versioned report center."""
    rows = connection.execute(
        "SELECT * FROM review_reports ORDER BY case_id,report_version"
    ).fetchall()
    for row in rows:
        report = json.loads(row["report_json"] or "{}")
        snapshot_json = _canonical_json(report)
        snapshot_sha256 = hashlib.sha256(snapshot_json.encode("utf-8")).hexdigest()
        snapshot_id = f"legacy-snapshot-{row['report_id']}"
        logical_report_id = f"case-report-{row['case_id']}"
        connection.execute(
            """INSERT OR IGNORE INTO report_data_snapshots(
                snapshot_id,case_id,source_task_id,snapshot_kind,snapshot_schema_version,
                snapshot_json,snapshot_sha256,conclusion_source,created_by,created_at,finalized_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                snapshot_id, row["case_id"], row["task_id"], "final", "CaseReportSnapshotV1",
                snapshot_json, snapshot_sha256, "legacy_review_report", row["generated_by"],
                row["generated_at"], row["generated_at"],
            ),
        )
        connection.execute(
            """INSERT OR IGNORE INTO reports(
                report_id,report_type,subject_type,subject_id,case_id,
                current_published_version_id,created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                logical_report_id, "single_case_review", "case", row["case_id"],
                row["case_id"], None, row["generated_at"], row["generated_at"],
            ),
        )
        connection.execute(
            """INSERT OR IGNORE INTO report_versions(
                report_version_id,report_id,snapshot_id,task_id,version_no,status,
                deterministic_report_json,ai_analysis_json,final_report_json,
                template_version,prompt_version,model_name,generation_method,
                created_by,created_at,published_at
            ) VALUES(?,?,?,?,?,'published',?,'{}',?,'legacy_fixed_template','none','',
                'legacy_fixed_template',?,?,?)""",
            (
                row["report_id"], logical_report_id, snapshot_id, row["task_id"],
                row["report_version"], snapshot_json, snapshot_json,
                row["generated_by"], row["generated_at"], row["generated_at"],
            ),
        )
        current = connection.execute(
            """SELECT report_version_id FROM report_versions
            WHERE report_id=? AND status='published'
            ORDER BY version_no DESC LIMIT 1""",
            (logical_report_id,),
        ).fetchone()
        if current:
            connection.execute(
                """UPDATE reports SET current_published_version_id=?,updated_at=?
                WHERE report_id=?""",
                (current["report_version_id"], row["generated_at"], logical_report_id),
            )


def mark_running_interrupted() -> int:
    now = time.time()
    with _LOCK, _connect() as connection:
        cursor = connection.execute(
            "UPDATE tasks SET status='interrupted', finished_at=?, error=? WHERE status IN ('queued','running')",
            (now, "服务重启导致任务中断"),
        )
        connection.execute(
            """UPDATE review_cases SET workflow_status='execution_abnormal',updated_at=?
            WHERE latest_task_id IN (SELECT task_id FROM tasks WHERE status='interrupted')""",
            (now,),
        )
        return cursor.rowcount


def cleanup_ai_traces() -> int:
    cutoff = time.time() - max(1, AI_TRACE_RETENTION_DAYS) * 86400
    with _LOCK, _connect() as connection:
        cursor = connection.execute("DELETE FROM ai_traces WHERE created_at < ?", (cutoff,))
        attempts = connection.execute(
            "DELETE FROM report_generation_attempts WHERE created_at < ?", (cutoff,)
        )
        return cursor.rowcount + attempts.rowcount


def create_task(
    task_id: str,
    snapshot: RuleSnapshot,
    materials: list[ExtractedMaterial],
    case_id: str | None = None,
    case_metadata: dict[str, Any] | None = None,
) -> None:
    case_id = case_id or f"case-{task_id}"
    now = time.time()
    extracted = _metadata_from_materials(materials, task_id)
    supplied = {key: str(value or "").strip() for key, value in (case_metadata or {}).items()}
    metadata = {**extracted, **{key: value for key, value in supplied.items() if value}}
    with _LOCK, _connect() as connection:
        existing_case = connection.execute(
            "SELECT * FROM review_cases WHERE case_id=?", (case_id,)
        ).fetchone()
        if existing_case and existing_case["process"] != snapshot.process:
            raise ValueError("案件登记流程与本次审核流程不一致")
        connection.execute(
            """INSERT INTO snapshots(
                snapshot_id,process,review_mode,sha256,prompt_version,
                model_config_json,rules_json,created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                snapshot.snapshot_id,
                snapshot.process,
                snapshot.review_mode,
                snapshot.sha256,
                snapshot.prompt_version,
                json.dumps(snapshot.model_config_snapshot, ensure_ascii=False),
                json.dumps([rule.model_dump() for rule in snapshot.rules], ensure_ascii=False),
                snapshot.created_at,
            ),
        )
        connection.execute(
            "INSERT INTO tasks(task_id,process,snapshot_id,status,materials_json,created_at) VALUES(?,?,?,?,?,?)",
            (
                task_id,
                snapshot.process,
                snapshot.snapshot_id,
                "queued",
                json.dumps([material.model_dump() for material in materials], ensure_ascii=False),
                now,
            ),
        )
        if existing_case:
            run_no = int(
                connection.execute(
                    "SELECT COALESCE(MAX(run_no),0)+1 FROM case_runs WHERE case_id=?", (case_id,)
                ).fetchone()[0]
            )
            connection.execute(
                """UPDATE review_cases SET latest_task_id=?,workflow_status='ai_reviewing',
                overall_risk='',issue_count=0,disposed_count=0,reviewer='',closed_at=NULL,
                product_code=COALESCE(NULLIF(?,''),product_code),
                product_name=COALESCE(NULLIF(?,''),product_name),
                institution_code=COALESCE(NULLIF(?,''),institution_code),
                institution_name=COALESCE(NULLIF(?,''),institution_name),
                submission_no=COALESCE(NULLIF(?,''),submission_no),metadata_json=?,updated_at=?
                WHERE case_id=?""",
                (
                    task_id,
                    metadata.get("product_code", ""),
                    metadata.get("product_name", ""),
                    metadata.get("institution_code", ""),
                    metadata.get("institution_name", ""),
                    metadata.get("submission_no", ""),
                    json.dumps(case_metadata or {}, ensure_ascii=False),
                    now,
                    case_id,
                ),
            )
        else:
            run_no = 1
            connection.execute(
                """INSERT INTO review_cases(
                    case_id,process,latest_task_id,product_code,product_name,institution_code,
                    institution_name,submission_no,workflow_status,metadata_json,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    case_id,
                    snapshot.process,
                    task_id,
                    metadata.get("product_code", ""),
                    metadata.get("product_name", ""),
                    metadata.get("institution_code", ""),
                    metadata.get("institution_name", ""),
                    metadata.get("submission_no", ""),
                    "ai_reviewing",
                    json.dumps(case_metadata or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        connection.execute(
            "INSERT INTO case_runs(case_id,task_id,run_no,created_at) VALUES(?,?,?,?)",
            (case_id, task_id, run_no, now),
        )


def set_task_status(task_id: str, status: str, error: str = "") -> None:
    now = time.time()
    fields = ["status=?", "error=?"]
    values: list[Any] = [status, error]
    if status == "running":
        fields.append("started_at=COALESCE(started_at, ?)")
        values.append(now)
    if status in {"done", "partial_failed", "failed", "cancelled", "interrupted"}:
        fields.append("finished_at=?")
        values.append(now)
    values.append(task_id)
    with _LOCK, _connect() as connection:
        connection.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE task_id=?", values)
        connection.execute(
            """UPDATE review_cases SET workflow_status=?,updated_at=?
            WHERE latest_task_id=? AND workflow_status!='completed'""",
            (_workflow_status(status), now, task_id),
        )


def request_cancel(task_id: str) -> None:
    with _LOCK, _connect() as connection:
        connection.execute("UPDATE tasks SET cancel_requested=1 WHERE task_id=?", (task_id,))


def reset_task_for_retry(task_id: str) -> None:
    with _LOCK, _connect() as connection:
        connection.execute(
            "UPDATE tasks SET status='queued', cancel_requested=0, error='', finished_at=NULL WHERE task_id=?",
            (task_id,),
        )
        connection.execute(
            """UPDATE review_cases SET workflow_status='ai_reviewing',updated_at=?
            WHERE latest_task_id=?""",
            (time.time(), task_id),
        )


def is_cancel_requested(task_id: str) -> bool:
    row = get_task_row(task_id)
    return bool(row and row["cancel_requested"])


def get_task_row(task_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        row = connection.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    return dict(row) if row else None


def get_task_materials(task_id: str) -> list[dict[str, Any]]:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            "SELECT materials_json FROM tasks WHERE task_id=?", (task_id,)
        ).fetchone()
    return json.loads(row["materials_json"] or "[]") if row else []


def get_snapshot(snapshot_id: str) -> RuleSnapshot | None:
    from ..services.rule_library import LibraryRule

    with _LOCK, _connect() as connection:
        row = connection.execute("SELECT * FROM snapshots WHERE snapshot_id=?", (snapshot_id,)).fetchone()
    if not row:
        return None
    return RuleSnapshot(
        snapshot_id=row["snapshot_id"],
        process=row["process"],
        review_mode=row["review_mode"] if "review_mode" in row.keys() else "all",
        sha256=row["sha256"],
        prompt_version=row["prompt_version"],
        model_config_snapshot=json.loads(row["model_config_json"]),
        rules=[LibraryRule.model_validate(item) for item in json.loads(row["rules_json"])],
        created_at=row["created_at"],
    )


def get_task_materials(task_id: str) -> list[ExtractedMaterial]:
    row = get_task_row(task_id)
    if not row:
        return []
    return [ExtractedMaterial.model_validate(item) for item in json.loads(row["materials_json"])]


def save_rule_result(task_id: str, result: RuleExecutionResult) -> None:
    with _LOCK, _connect() as connection:
        connection.execute(
            """INSERT INTO rule_results VALUES(?,?,?,?,?,?)
            ON CONFLICT(task_id,rule_id) DO UPDATE SET
              status=excluded.status,
              execution_method=excluded.execution_method,
              result_json=excluded.result_json,
              updated_at=excluded.updated_at""",
            (
                task_id,
                result.rule_id,
                result.status,
                result.execution_method,
                result.model_dump_json(),
                time.time(),
            ),
        )


def load_rule_results(task_id: str) -> list[RuleExecutionResult]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            "SELECT result_json FROM rule_results WHERE task_id=? ORDER BY rule_id", (task_id,)
        ).fetchall()
    return [RuleExecutionResult.model_validate_json(row["result_json"]) for row in rows]


def replace_issues(task_id: str, issues: list[Issue]) -> None:
    with _LOCK, _connect() as connection:
        connection.execute("DELETE FROM issues WHERE task_id=?", (task_id,))
        connection.executemany(
            "INSERT INTO issues VALUES(?,?,?,?)",
            [(task_id, issue.issue_id, issue.rule_id, issue.model_dump_json()) for issue in issues],
        )
        risk = ""
        if any(issue.risk_level == "高风险" for issue in issues):
            risk = "高风险"
        elif any(issue.risk_level == "中风险" for issue in issues):
            risk = "中风险"
        elif issues:
            risk = "低风险"
        connection.execute(
            """UPDATE review_cases SET issue_count=?,overall_risk=?,updated_at=?
            WHERE latest_task_id=?""",
            (len(issues), risk, time.time(), task_id),
        )


def load_issues(task_id: str) -> list[Issue]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            "SELECT issue_json FROM issues WHERE task_id=? ORDER BY issue_id", (task_id,)
        ).fetchall()
    return [Issue.model_validate_json(row["issue_json"]) for row in rows]


def save_batch(task_id: str, log: BatchLog, request_payload: dict[str, Any]) -> None:
    with _LOCK, _connect() as connection:
        connection.execute(
            """INSERT INTO batches VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(task_id,batch_id) DO UPDATE SET
              status=excluded.status,
              log_json=excluded.log_json,
              request_json=excluded.request_json,
              updated_at=excluded.updated_at""",
            (
                task_id,
                log.batch_id,
                log.status,
                log.execution_method,
                json.dumps(log.rule_ids, ensure_ascii=False),
                json.dumps(request_payload, ensure_ascii=False),
                log.model_dump_json(),
                time.time(),
            ),
        )


def load_batches(task_id: str) -> list[BatchLog]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            "SELECT log_json FROM batches WHERE task_id=? ORDER BY batch_id", (task_id,)
        ).fetchall()
    return [BatchLog.model_validate_json(row["log_json"]) for row in rows]


def load_failed_batch_rule_ids(task_id: str) -> set[str]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            "SELECT rule_ids_json FROM batches WHERE task_id=? AND status='failed'", (task_id,)
        ).fetchall()
    return {rule_id for row in rows for rule_id in json.loads(row["rule_ids_json"])}


def clear_failed_batches(task_id: str) -> None:
    with _LOCK, _connect() as connection:
        connection.execute("DELETE FROM batches WHERE task_id=? AND status='failed'", (task_id,))


def delete_rule_results(task_id: str, rule_ids: set[str]) -> None:
    if not rule_ids:
        return
    placeholders = ",".join("?" for _ in rule_ids)
    with _LOCK, _connect() as connection:
        connection.execute(
            f"DELETE FROM rule_results WHERE task_id=? AND rule_id IN ({placeholders})",
            [task_id, *sorted(rule_ids)],
        )


def save_ai_trace(
    task_id: str,
    batch_id: str,
    request_payload: dict[str, Any],
    response_text: str,
    response_payload: dict[str, Any],
) -> None:
    with _LOCK, _connect() as connection:
        connection.execute(
            """INSERT INTO ai_traces VALUES(?,?,?,?,?,?)
            ON CONFLICT(task_id,batch_id) DO UPDATE SET
              request_json=excluded.request_json,
              response_text=excluded.response_text,
              response_json=excluded.response_json,
              created_at=excluded.created_at""",
            (
                task_id,
                batch_id,
                json.dumps(request_payload, ensure_ascii=False),
                response_text,
                json.dumps(response_payload, ensure_ascii=False),
                time.time(),
            ),
        )


def add_event(task_id: str, event_type: str, data: dict[str, Any]) -> int:
    with _LOCK, _connect() as connection:
        cursor = connection.execute(
            "INSERT INTO events(task_id,event_type,data_json,created_at) VALUES(?,?,?,?)",
            (task_id, event_type, json.dumps(data, ensure_ascii=False), time.time()),
        )
        return int(cursor.lastrowid)


def load_events(task_id: str, after_id: int = 0) -> list[dict[str, Any]]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            "SELECT * FROM events WHERE task_id=? AND event_id>? ORDER BY event_id",
            (task_id, after_id),
        ).fetchall()
    return [
        {
            "event_id": row["event_id"],
            "event_type": row["event_type"],
            "data": json.loads(row["data_json"]),
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def _task_elapsed_seconds(created_at: float | None, finished_at: float | None) -> float | None:
    if created_at is None or finished_at is None:
        return None
    return max(0.0, float(finished_at) - float(created_at))


def get_case(case_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            """SELECT review_cases.*,tasks.status AS execution_status,tasks.snapshot_id,
            tasks.created_at AS task_created_at,tasks.started_at,tasks.finished_at,tasks.error
            FROM review_cases LEFT JOIN tasks ON tasks.task_id=review_cases.latest_task_id
            WHERE review_cases.case_id=?""",
            (case_id,),
        ).fetchone()
    if not row:
        return None
    result = dict(row)
    result["metadata"] = json.loads(result.pop("metadata_json") or "{}")
    result["ai_review_duration_seconds"] = _task_elapsed_seconds(
        result.get("task_created_at"), result.get("finished_at")
    )
    return result


def get_case_for_task(task_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            "SELECT case_id FROM case_runs WHERE task_id=?", (task_id,)
        ).fetchone()
    return get_case(row["case_id"]) if row else None


def list_cases(
    *,
    process: str = "",
    execution_status: str = "",
    workflow_status: str = "",
    risk: str = "",
    reviewer: str = "",
    keyword: str = "",
    created_from: float | None = None,
    created_to: float | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    filters: list[str] = []
    values: list[Any] = []
    if process:
        filters.append("c.process=?")
        values.append(process)
    if execution_status:
        filters.append("t.status=?")
        values.append(execution_status)
    if workflow_status:
        filters.append("c.workflow_status=?")
        values.append(workflow_status)
    if risk:
        filters.append("c.overall_risk=?")
        values.append(risk)
    if reviewer:
        filters.append("c.reviewer=?")
        values.append(reviewer)
    if created_from is not None:
        filters.append("c.created_at>=?")
        values.append(created_from)
    if created_to is not None:
        filters.append("c.created_at<=?")
        values.append(created_to)
    if keyword:
        filters.append(
            "(c.product_code LIKE ? OR c.product_name LIKE ? OR c.institution_name LIKE ? "
            "OR c.case_id LIKE ? OR c.latest_task_id LIKE ?)"
        )
        like = f"%{keyword}%"
        values.extend([like] * 5)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    base = (
        "FROM review_cases c LEFT JOIN tasks t ON t.task_id=c.latest_task_id "
        "LEFT JOIN snapshots s ON s.snapshot_id=t.snapshot_id "
        f"{where}"
    )
    offset = (page - 1) * page_size
    with _LOCK, _connect() as connection:
        total = int(connection.execute(f"SELECT COUNT(*) {base}", values).fetchone()[0])
        rows = connection.execute(
            f"""SELECT c.*,t.status AS execution_status,t.created_at AS task_created_at,
            t.started_at,t.finished_at,t.error,
            (SELECT COUNT(*) FROM case_runs r WHERE r.case_id=c.case_id) AS run_count,
            (SELECT COUNT(*) FROM report_versions rv
             JOIN reports rp ON rp.report_id=rv.report_id
             WHERE rp.case_id=c.case_id AND rv.status IN ('published','superseded')) AS report_count,
            s.rules_json,
            (SELECT COUNT(*) FROM rule_results rr WHERE rr.task_id=c.latest_task_id) AS completed_rule_count
            {base} ORDER BY c.updated_at DESC LIMIT ? OFFSET ?""",
            [*values, page_size, offset],
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        item["rule_count"] = len(json.loads(item.pop("rules_json") or "[]"))
        item["ai_review_duration_seconds"] = _task_elapsed_seconds(
            item.get("task_created_at"), item.get("finished_at")
        )
        items.append(item)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def update_case_metadata(case_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
    allowed = {
        "product_code", "product_name", "institution_code", "institution_name", "submission_no"
    }
    assignments: list[str] = []
    values: list[Any] = []
    for key in allowed:
        if key in changes:
            assignments.append(f"{key}=?")
            values.append(str(changes[key] or "").strip())
    if not assignments:
        return get_case(case_id)
    assignments.append("updated_at=?")
    values.extend([time.time(), case_id])
    with _LOCK, _connect() as connection:
        cursor = connection.execute(
            f"UPDATE review_cases SET {','.join(assignments)} WHERE case_id=?", values
        )
    return get_case(case_id) if cursor.rowcount else None


def delete_cases(case_ids: list[str]) -> dict[str, Any]:
    normalized = list(dict.fromkeys(case_id.strip() for case_id in case_ids if case_id.strip()))
    if not normalized:
        return {"deleted_count": 0, "requested_count": 0}
    placeholders = ",".join("?" for _ in normalized)
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            f"""SELECT c.case_id,t.status FROM review_cases c
            LEFT JOIN tasks t ON t.task_id=c.latest_task_id
            WHERE c.case_id IN ({placeholders})""",
            normalized,
        ).fetchall()
        active = [row["case_id"] for row in rows if row["status"] in {"queued", "running"}]
        if active:
            raise RuntimeError(f"仍在执行的案件不能删除：{', '.join(active)}")
        existing = [row["case_id"] for row in rows]
        if not existing:
            return {"deleted_count": 0, "requested_count": len(normalized)}
        existing_placeholders = ",".join("?" for _ in existing)
        task_rows = connection.execute(
            f"""SELECT r.task_id,t.snapshot_id FROM case_runs r
            JOIN tasks t ON t.task_id=r.task_id
            WHERE r.case_id IN ({existing_placeholders})""",
            existing,
        ).fetchall()
        task_ids = [row["task_id"] for row in task_rows]
        snapshot_ids = list(dict.fromkeys(row["snapshot_id"] for row in task_rows))
        connection.execute(
            f"""DELETE FROM report_render_contexts WHERE snapshot_id IN (
            SELECT snapshot_id FROM report_data_snapshots
            WHERE case_id IN ({existing_placeholders}))""",
            existing,
        )
        connection.execute(
            f"DELETE FROM review_cases WHERE case_id IN ({existing_placeholders})", existing
        )
        if task_ids:
            task_placeholders = ",".join("?" for _ in task_ids)
            connection.execute(
                f"DELETE FROM tasks WHERE task_id IN ({task_placeholders})", task_ids
            )
        if snapshot_ids:
            snapshot_placeholders = ",".join("?" for _ in snapshot_ids)
            connection.execute(
                f"""DELETE FROM snapshots WHERE snapshot_id IN ({snapshot_placeholders})
                AND snapshot_id NOT IN (SELECT snapshot_id FROM tasks)""",
                snapshot_ids,
            )
    return {"deleted_count": len(existing), "requested_count": len(normalized)}


def list_case_runs(case_id: str) -> list[dict[str, Any]]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            """SELECT r.*,t.process,t.status,t.snapshot_id,t.created_at AS task_created_at,
            t.started_at,t.finished_at,t.error,p.report_version_id AS report_id,
            p.version_no AS report_version,p.published_at AS generated_at
            FROM case_runs r JOIN tasks t ON t.task_id=r.task_id
            LEFT JOIN report_versions p ON p.report_version_id=(
                SELECT p2.report_version_id FROM report_versions p2
                WHERE p2.task_id=r.task_id AND p2.status IN ('published','superseded')
                ORDER BY p2.version_no DESC LIMIT 1
            )
            WHERE r.case_id=? ORDER BY r.run_no DESC""",
            (case_id,),
        ).fetchall()
    runs = [dict(row) for row in rows]
    for run in runs:
        run["ai_review_duration_seconds"] = _task_elapsed_seconds(
            run.get("task_created_at"), run.get("finished_at")
        )
    return runs


def case_contains_task(case_id: str, task_id: str) -> bool:
    with _LOCK, _connect() as connection:
        return connection.execute(
            "SELECT 1 FROM case_runs WHERE case_id=? AND task_id=?", (case_id, task_id)
        ).fetchone() is not None


def has_final_report_snapshot(task_id: str) -> bool:
    with _LOCK, _connect() as connection:
        return connection.execute(
            """SELECT 1 FROM report_data_snapshots
            WHERE source_task_id=? AND snapshot_kind='final'""", (task_id,)
        ).fetchone() is not None


def get_case_report_state(case_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            """SELECT r.report_id,rv.report_version_id,rv.task_id,rv.version_no,
            rv.status,rv.generation_method,j.job_id,j.status AS job_status,j.error
            FROM reports r JOIN report_versions rv ON rv.report_version_id=(
                SELECT rv2.report_version_id FROM report_versions rv2
                WHERE rv2.report_id=r.report_id ORDER BY rv2.created_at DESC LIMIT 1
            ) LEFT JOIN report_generation_jobs j ON j.job_id=(
                SELECT j2.job_id FROM report_generation_jobs j2
                WHERE j2.report_version_id=rv.report_version_id ORDER BY j2.created_at DESC LIMIT 1
            ) WHERE r.case_id=?""", (case_id,)
        ).fetchone()
    return dict(row) if row else None


def list_dispositions(task_id: str) -> list[dict[str, Any]]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            "SELECT * FROM issue_dispositions WHERE task_id=? ORDER BY created_at", (task_id,)
        ).fetchall()
    return [dict(row) for row in rows]


def save_disposition(
    task_id: str,
    issue_id: str,
    status: str,
    comment: str,
    reviewer: str,
    expected_version: int,
) -> dict[str, Any]:
    now = time.time()
    with _LOCK, _connect() as connection:
        _mark_review_started(connection, task_id, now)
        existing = connection.execute(
            "SELECT * FROM issue_dispositions WHERE task_id=? AND issue_id=?",
            (task_id, issue_id),
        ).fetchone()
        before = dict(existing) if existing else {}
        if existing:
            if int(existing["version"]) != expected_version:
                raise RuntimeError("处置记录已被其他操作更新")
            version = expected_version + 1
            connection.execute(
                """UPDATE issue_dispositions SET status=?,comment=?,reviewer=?,version=?,updated_at=?
                WHERE disposition_id=?""",
                (status, comment, reviewer, version, now, existing["disposition_id"]),
            )
            disposition_id = existing["disposition_id"]
            action = "update"
        else:
            if expected_version != 0:
                raise RuntimeError("处置记录版本不匹配")
            version = 1
            disposition_id = uuid.uuid4().hex
            connection.execute(
                "INSERT INTO issue_dispositions VALUES(?,?,?,?,?,?,?,?,?)",
                (disposition_id, task_id, issue_id, status, comment, reviewer, version, now, now),
            )
            action = "create"
        current = dict(
            connection.execute(
                "SELECT * FROM issue_dispositions WHERE disposition_id=?", (disposition_id,)
            ).fetchone()
        )
        connection.execute(
            "INSERT INTO disposition_history VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                uuid.uuid4().hex,
                disposition_id,
                task_id,
                issue_id,
                action,
                json.dumps(before, ensure_ascii=False),
                json.dumps(current, ensure_ascii=False),
                comment,
                reviewer,
                now,
            ),
        )
        count = int(
            connection.execute(
                "SELECT COUNT(*) FROM issue_dispositions WHERE task_id=?", (task_id,)
            ).fetchone()[0]
        )
        connection.execute(
            """UPDATE review_cases SET disposed_count=?,reviewer=?,updated_at=?
            WHERE latest_task_id=?""",
            (count, reviewer, now, task_id),
        )
    return current


def list_activity(task_id: str) -> list[dict[str, Any]]:
    with _LOCK, _connect() as connection:
        histories = connection.execute(
            "SELECT * FROM disposition_history WHERE task_id=?", (task_id,)
        ).fetchall()
        manual = connection.execute(
            "SELECT * FROM manual_issues WHERE task_id=?", (task_id,)
        ).fetchall()
        report = connection.execute(
            """SELECT rv.report_version_id AS report_id,rv.version_no AS report_version,
            rv.created_by AS generated_by,rv.published_at AS generated_at
            FROM report_versions rv WHERE rv.task_id=?
            AND rv.status IN ('published','superseded')""", (task_id,)
        ).fetchall()
        comments = connection.execute(
            "SELECT * FROM review_comments WHERE task_id=?", (task_id,)
        ).fetchall()
    items = [
        {**dict(row), "activity_type": "disposition", "activity_at": row["created_at"]}
        for row in histories
    ]
    items.extend(
        {**dict(row), "activity_type": "manual_issue", "activity_at": row["updated_at"]}
        for row in manual
    )
    items.extend(
        {**dict(row), "activity_type": "report", "activity_at": row["generated_at"]}
        for row in report
    )
    items.extend(
        {**dict(row), "activity_type": "comments", "activity_at": row["updated_at"]}
        for row in comments
    )
    return sorted(items, key=lambda item: item["activity_at"], reverse=True)


def create_manual_issue(task_id: str, payload: dict[str, Any], reviewer: str) -> dict[str, Any]:
    now = time.time()
    issue_id = f"MANUAL-{uuid.uuid4().hex[:10]}"
    with _LOCK, _connect() as connection:
        _mark_review_started(connection, task_id, now)
        connection.execute(
            "INSERT INTO manual_issues VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                issue_id,
                task_id,
                payload["risk_level"],
                payload["review_dimension"],
                payload["summary"],
                json.dumps(payload.get("evidence", []), ensure_ascii=False),
                payload.get("basis_text", ""),
                payload.get("suggestion", ""),
                reviewer,
                now,
                now,
            ),
        )
        row = connection.execute(
            "SELECT * FROM manual_issues WHERE manual_issue_id=?", (issue_id,)
        ).fetchone()
    return _manual_issue_view(row)


def _manual_issue_view(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["evidence"] = json.loads(item.pop("evidence_json") or "[]")
    return item


def list_manual_issues(task_id: str) -> list[dict[str, Any]]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            "SELECT * FROM manual_issues WHERE task_id=? ORDER BY created_at", (task_id,)
        ).fetchall()
    return [_manual_issue_view(row) for row in rows]


def update_manual_issue(
    task_id: str, manual_issue_id: str, payload: dict[str, Any], reviewer: str
) -> dict[str, Any] | None:
    now = time.time()
    with _LOCK, _connect() as connection:
        cursor = connection.execute(
            """UPDATE manual_issues SET risk_level=?,review_dimension=?,summary=?,evidence_json=?,
            basis_text=?,suggestion=?,creator=?,updated_at=? WHERE task_id=? AND manual_issue_id=?""",
            (
                payload["risk_level"], payload["review_dimension"], payload["summary"],
                json.dumps(payload.get("evidence", []), ensure_ascii=False),
                payload.get("basis_text", ""), payload.get("suggestion", ""), reviewer, now,
                task_id, manual_issue_id,
            ),
        )
        row = connection.execute(
            "SELECT * FROM manual_issues WHERE manual_issue_id=?", (manual_issue_id,)
        ).fetchone()
    return _manual_issue_view(row) if cursor.rowcount and row else None


def delete_manual_issue(task_id: str, manual_issue_id: str) -> bool:
    with _LOCK, _connect() as connection:
        cursor = connection.execute(
            "DELETE FROM manual_issues WHERE task_id=? AND manual_issue_id=?",
            (task_id, manual_issue_id),
        )
    return bool(cursor.rowcount)


def get_comments(task_id: str) -> dict[str, Any]:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            "SELECT * FROM review_comments WHERE task_id=?", (task_id,)
        ).fetchone()
    return dict(row) if row else {
        "task_id": task_id,
        "standard_comment": "",
        "custom_comment": "",
        "incomplete_acknowledgement": "",
        "reviewer": "",
        "updated_at": 0,
    }


def save_comments(task_id: str, payload: dict[str, Any], reviewer: str) -> dict[str, Any]:
    now = time.time()
    with _LOCK, _connect() as connection:
        _mark_review_started(connection, task_id, now)
        connection.execute(
            """INSERT INTO review_comments VALUES(?,?,?,?,?,?)
            ON CONFLICT(task_id) DO UPDATE SET standard_comment=excluded.standard_comment,
            custom_comment=excluded.custom_comment,
            incomplete_acknowledgement=excluded.incomplete_acknowledgement,
            reviewer=excluded.reviewer,updated_at=excluded.updated_at""",
            (
                task_id,
                payload.get("standard_comment", ""),
                payload.get("custom_comment", ""),
                payload.get("incomplete_acknowledgement", ""),
                reviewer,
                now,
            ),
        )
    return get_comments(task_id)


def _json_value(value: str | None) -> dict[str, Any]:
    return json.loads(value or "{}")


def _version_view(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    item = dict(row)
    for key in ("deterministic_report_json", "ai_analysis_json", "final_report_json"):
        item[key.removesuffix("_json")] = _json_value(item.pop(key, "{}"))
    item["auto_publish"] = bool(item.get("auto_publish", 0))
    return item


def _snapshot_view(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    item = dict(row)
    item["snapshot"] = _json_value(item.pop("snapshot_json"))
    return item


def _ensure_logical_report(
    connection: sqlite3.Connection, case_id: str, now: float
) -> str:
    row = connection.execute(
        """SELECT report_id FROM reports WHERE report_type='single_case_review'
        AND subject_type='case' AND subject_id=?""",
        (case_id,),
    ).fetchone()
    if row:
        return str(row["report_id"])
    report_id = uuid.uuid4().hex
    connection.execute(
        """INSERT INTO reports(report_id,report_type,subject_type,subject_id,case_id,
        created_at,updated_at) VALUES(?,'single_case_review','case',?,?,?,?)""",
        (report_id, case_id, case_id, now, now),
    )
    return report_id


def _insert_snapshot(
    connection: sqlite3.Connection,
    case_id: str,
    task_id: str,
    snapshot: dict[str, Any],
    reviewer: str,
    kind: str,
    now: float,
) -> tuple[str, str]:
    serialized = _canonical_json(snapshot)
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    existing = connection.execute(
        """SELECT * FROM report_data_snapshots WHERE case_id=? AND source_task_id=?
        AND snapshot_kind=? AND snapshot_sha256=?""",
        (case_id, task_id, kind, digest),
    ).fetchone()
    if existing:
        return str(existing["snapshot_id"]), digest
    if kind == "final":
        final = connection.execute(
            "SELECT * FROM report_data_snapshots WHERE source_task_id=? AND snapshot_kind='final'",
            (task_id,),
        ).fetchone()
        if final:
            raise RuntimeError("该运行的正式报告数据已固化，不能更改")
    snapshot_id = uuid.uuid4().hex
    connection.execute(
        """INSERT INTO report_data_snapshots(
        snapshot_id,case_id,source_task_id,snapshot_kind,snapshot_schema_version,snapshot_json,
        snapshot_sha256,conclusion_source,created_by,created_at,finalized_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (
            snapshot_id, case_id, task_id, kind, "CaseReportSnapshotV1", serialized,
            digest, "platform_review", reviewer, now, now if kind == "final" else None,
        ),
    )
    return snapshot_id, digest


def _insert_version_and_job(
    connection: sqlite3.Connection,
    report_id: str,
    snapshot_id: str,
    task_id: str,
    deterministic_report: dict[str, Any],
    reviewer: str,
    trigger_type: str,
    auto_publish: bool,
    now: float,
    template_version_id: str | None = None,
    render_context_id: str | None = None,
) -> tuple[str, str]:
    version_id = uuid.uuid4().hex
    job_id = uuid.uuid4().hex
    deterministic_json = _canonical_json(deterministic_report)
    connection.execute(
        """INSERT INTO report_versions(
        report_version_id,report_id,snapshot_id,task_id,version_no,status,
        deterministic_report_json,ai_analysis_json,final_report_json,
        template_version,prompt_version,created_by,created_at,template_version_id,render_context_id
        ) VALUES(?,?,?,?,NULL,'draft',?,'{}',?,'structured_single_case_v1',
        'report_analysis_v2',?,?,?,?)""",
        (
            version_id, report_id, snapshot_id, task_id, deterministic_json,
            deterministic_json, reviewer, now, template_version_id, render_context_id,
        ),
    )
    connection.execute(
        """INSERT INTO report_generation_jobs(
        job_id,report_version_id,status,trigger_type,auto_publish,created_at
        ) VALUES(?,?,'pending',?,?,?)""",
        (job_id, version_id, trigger_type, int(auto_publish), now),
    )
    connection.execute("UPDATE reports SET updated_at=? WHERE report_id=?", (now, report_id))
    return version_id, job_id


def complete_case_with_report_job(
    case_id: str,
    task_id: str,
    snapshot: dict[str, Any],
    reviewer: str,
) -> dict[str, Any]:
    """Freeze review facts and enqueue report generation in one transaction."""
    now = time.time()
    with _LOCK, _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        case = connection.execute(
            "SELECT * FROM review_cases WHERE case_id=?", (case_id,)
        ).fetchone()
        task = connection.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        run = connection.execute(
            "SELECT 1 FROM case_runs WHERE case_id=? AND task_id=?", (case_id, task_id)
        ).fetchone()
        if not case or not task or not run:
            raise RuntimeError("案件或审核运行不存在")
        if case["latest_task_id"] != task_id:
            raise RuntimeError("历史审核运行不能完成审查")
        if task["status"] not in {"done", "partial_failed"}:
            raise RuntimeError("规则审核未正常结束")
        issue_count = int(connection.execute(
            "SELECT COUNT(*) FROM issues WHERE task_id=?", (task_id,)
        ).fetchone()[0])
        disposed_count = int(connection.execute(
            "SELECT COUNT(*) FROM issue_dispositions WHERE task_id=?", (task_id,)
        ).fetchone()[0])
        if disposed_count < issue_count:
            raise RuntimeError(f"仍有 {issue_count - disposed_count} 条AI问题未处置")
        case_facts = snapshot.get("case") or {}
        for key in (
            "case_id", "process", "product_code", "product_name", "institution_code",
            "institution_name", "submission_no",
        ):
            if case_facts.get(key) != case[key]:
                raise RuntimeError("案件信息已变更，请刷新报告数据后重试")
        stored_dispositions = {
            row["issue_id"]: dict(row)
            for row in connection.execute(
                "SELECT * FROM issue_dispositions WHERE task_id=?", (task_id,)
            ).fetchall()
        }
        snapshot_ai_issues = [item for item in snapshot.get("issues", []) if item.get("source") == "ai"]
        for item in snapshot_ai_issues:
            current = stored_dispositions.get(item.get("issue_id"))
            frozen = item.get("disposition") or {}
            if not current or any(
                frozen.get(key) != current[key]
                for key in ("status", "comment", "reviewer", "version")
            ):
                raise RuntimeError("问题处置已变更，请刷新报告数据后重试")
        stored_manual = {
            row["manual_issue_id"]: dict(row)
            for row in connection.execute(
                "SELECT * FROM manual_issues WHERE task_id=?", (task_id,)
            ).fetchall()
        }
        snapshot_manual = [item for item in snapshot.get("issues", []) if item.get("source") == "manual"]
        if {item.get("manual_issue_id") for item in snapshot_manual} != set(stored_manual):
            raise RuntimeError("人工问题已变更，请刷新报告数据后重试")
        for item in snapshot_manual:
            current = stored_manual[item["manual_issue_id"]]
            if any(
                item.get(key, "") != current[key]
                for key in ("risk_level", "review_dimension", "summary", "basis_text", "suggestion", "creator")
            ) or item.get("evidence", []) != json.loads(current["evidence_json"] or "[]"):
                raise RuntimeError("人工问题已变更，请刷新报告数据后重试")
        stored_comments = connection.execute(
            "SELECT * FROM review_comments WHERE task_id=?", (task_id,)
        ).fetchone()
        current_comments = dict(stored_comments) if stored_comments else {
            "standard_comment": "", "custom_comment": "", "incomplete_acknowledgement": "",
        }
        frozen_comments = snapshot.get("comments") or {}
        if any(
            frozen_comments.get(key, "") != current_comments[key]
            for key in ("standard_comment", "custom_comment", "incomplete_acknowledgement")
        ):
            raise RuntimeError("审查意见已变更，请刷新报告数据后重试")
        existing = connection.execute(
            """SELECT rv.*,j.job_id,j.status AS job_status,j.auto_publish
            FROM report_versions rv LEFT JOIN report_generation_jobs j
            ON j.report_version_id=rv.report_version_id WHERE rv.task_id=?
            ORDER BY rv.created_at DESC LIMIT 1""",
            (task_id,),
        ).fetchone()
        if existing and connection.execute(
            "SELECT 1 FROM report_data_snapshots WHERE snapshot_id=? AND snapshot_kind='final'",
            (existing["snapshot_id"],),
        ).fetchone():
            return _version_view(existing) or {}
        snapshot_id, digest = _insert_snapshot(
            connection, case_id, task_id, snapshot, reviewer, "final", now
        )
        from ..services.report_template_service import (
            get_default_template,
            insert_render_context,
        )

        template = get_default_template(case["process"], connection=connection)
        if not template:
            raise RuntimeError("当前登记流程没有可用的默认发布模板")
        render_context_id, _, _ = insert_render_context(
            connection, snapshot_id, template["template_version_id"], snapshot,
            template["definition"], reviewer, now,
        )
        report_id = _ensure_logical_report(connection, case_id, now)
        version_id, job_id = _insert_version_and_job(
            connection, report_id, snapshot_id, task_id, snapshot, reviewer,
            "case_completion", True, now,
            template["template_version_id"], render_context_id,
        )
        cursor = connection.execute(
            """UPDATE review_cases SET workflow_status='completed',reviewer=?,closed_at=?,
            updated_at=?,overall_risk=? WHERE case_id=? AND latest_task_id=?""",
            (reviewer, now, now, snapshot.get("overall_risk", ""), case_id, task_id),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("案件状态已变更，请刷新后重试")
    return {
        "report_id": report_id,
        "report_version_id": version_id,
        "snapshot_id": snapshot_id,
        "snapshot_sha256": digest,
        "job_id": job_id,
        "status": "draft",
        "job_status": "pending",
        "task_id": task_id,
        "case_id": case_id,
        "report": snapshot,
        "template_version_id": template["template_version_id"],
        "render_context_id": render_context_id,
    }


def create_draft_report_job(
    case_id: str,
    task_id: str,
    snapshot: dict[str, Any],
    reviewer: str,
    *,
    trigger_type: str = "manual_generation",
    snapshot_id: str | None = None,
    template_version_id: str | None = None,
) -> dict[str, Any]:
    now = time.time()
    with _LOCK, _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if not connection.execute(
            "SELECT 1 FROM case_runs WHERE case_id=? AND task_id=?", (case_id, task_id)
        ).fetchone():
            raise RuntimeError("审核运行不属于该案件")
        if snapshot_id:
            stored = connection.execute(
                """SELECT snapshot_id FROM report_data_snapshots
                WHERE snapshot_id=? AND case_id=?""", (snapshot_id, case_id)
            ).fetchone()
            if not stored:
                raise RuntimeError("报告数据快照不存在")
        else:
            snapshot_id, _ = _insert_snapshot(
                connection, case_id, task_id, snapshot, reviewer, "preview", now
            )
        from ..services.report_template_service import (
            get_default_template,
            get_template_version,
            insert_render_context,
        )

        template = (
            get_template_version(template_version_id, connection=connection)
            if template_version_id else get_default_template(str((snapshot.get("case") or {}).get("process") or ""), connection=connection)
        )
        if not template:
            raise RuntimeError("报告模板版本不存在或当前流程没有默认模板")
        if template["template_status"] != "active":
            raise RuntimeError("已归档模板不能用于生成报告")
        if template["process"] != str((snapshot.get("case") or {}).get("process") or ""):
            raise RuntimeError("模板不适用于该案件的登记流程")
        if template["status"] not in {"draft", "published", "superseded"}:
            raise RuntimeError("模板版本状态不允许生成报告")
        render_context_id, _, _ = insert_render_context(
            connection, snapshot_id, template["template_version_id"], snapshot,
            template["definition"], reviewer, now,
        )
        report_id = _ensure_logical_report(connection, case_id, now)
        version_id, job_id = _insert_version_and_job(
            connection, report_id, snapshot_id, task_id, snapshot, reviewer,
            trigger_type, False, now,
            template["template_version_id"], render_context_id,
        )
    return {
        "report_id": report_id, "report_version_id": version_id,
        "snapshot_id": snapshot_id, "job_id": job_id,
        "status": "draft", "job_status": "pending",
        "template_version_id": template["template_version_id"],
        "render_context_id": render_context_id,
    }


def get_report_snapshot(snapshot_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            "SELECT * FROM report_data_snapshots WHERE snapshot_id=?", (snapshot_id,)
        ).fetchone()
    return _snapshot_view(row)


def get_report_render_context(render_context_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            "SELECT * FROM report_render_contexts WHERE render_context_id=?",
            (render_context_id,),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["variables"] = json.loads(item.pop("variables_json") or "{}")
    item["metrics"] = json.loads(item.pop("metrics_json") or "{}")
    return item


def requeue_running_report_jobs() -> int:
    with _LOCK, _connect() as connection:
        cursor = connection.execute(
            """UPDATE report_generation_jobs SET status='pending',started_at=NULL,
            error=CASE WHEN error='' THEN '服务重启后自动恢复' ELSE error END
            WHERE status='running'"""
        )
        return cursor.rowcount


def list_pending_report_job_ids() -> list[str]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            "SELECT job_id FROM report_generation_jobs WHERE status='pending' ORDER BY created_at"
        ).fetchall()
    return [str(row["job_id"]) for row in rows]


def claim_report_job(job_id: str, request: dict[str, Any]) -> dict[str, Any] | None:
    now = time.time()
    with _LOCK, _connect() as connection:
        cursor = connection.execute(
            """UPDATE report_generation_jobs SET status='running',attempt_count=attempt_count+1,
            request_json=?,started_at=?,finished_at=NULL,error=''
            WHERE job_id=? AND status='pending'""",
            (_canonical_json(request), now, job_id),
        )
        if not cursor.rowcount:
            return None
        row = connection.execute(
            """SELECT j.*,rv.snapshot_id,rv.report_id,rv.task_id,rv.deterministic_report_json,
            rv.created_by,rv.template_version_id,rv.render_context_id
            FROM report_generation_jobs j JOIN report_versions rv
            ON rv.report_version_id=j.report_version_id WHERE j.job_id=?""",
            (job_id,),
        ).fetchone()
    item = dict(row)
    item["deterministic_report"] = _json_value(item.pop("deterministic_report_json"))
    item["auto_publish"] = bool(item["auto_publish"])
    return item


def record_report_generation_attempt(
    job_id: str,
    attempt_no: int,
    prompt_version: str,
    request: dict[str, Any],
    response_text: str,
    parsed: dict[str, Any],
    validation_error: str,
    input_tokens: int,
    output_tokens: int,
) -> None:
    with _LOCK, _connect() as connection:
        connection.execute(
            """INSERT INTO report_generation_attempts(
            attempt_id,job_id,attempt_no,prompt_version,request_json,response_text,
            parsed_json,validation_error,input_tokens,output_tokens,created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(job_id,attempt_no) DO UPDATE SET
            prompt_version=excluded.prompt_version,request_json=excluded.request_json,
            response_text=excluded.response_text,parsed_json=excluded.parsed_json,
            validation_error=excluded.validation_error,input_tokens=excluded.input_tokens,
            output_tokens=excluded.output_tokens,created_at=excluded.created_at""",
            (
                uuid.uuid4().hex, job_id, attempt_no, prompt_version,
                _canonical_json(request), response_text,
                _canonical_json(parsed), validation_error[:4000],
                input_tokens, output_tokens, time.time(),
            ),
        )


def list_report_generation_attempts(job_id: str) -> list[dict[str, Any]]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            """SELECT * FROM report_generation_attempts
            WHERE job_id=? ORDER BY attempt_no""", (job_id,)
        ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["request"] = _json_value(item.pop("request_json"))
        item["parsed"] = _json_value(item.pop("parsed_json"))
        items.append(item)
    return items


def _publish_version(
    connection: sqlite3.Connection, version_id: str, reviewer: str, now: float
) -> int:
    row = connection.execute(
        "SELECT * FROM report_versions WHERE report_version_id=?", (version_id,)
    ).fetchone()
    if not row:
        raise RuntimeError("报告版本不存在")
    if row["status"] == "published":
        return int(row["version_no"])
    if row["status"] != "draft":
        raise RuntimeError("只能发布草稿报告")
    generation_job = connection.execute(
        """SELECT status FROM report_generation_jobs WHERE report_version_id=?
        ORDER BY created_at DESC LIMIT 1""", (version_id,)
    ).fetchone()
    if generation_job and generation_job["status"] != "succeeded":
        raise RuntimeError("报告尚未成功生成")
    version_no = int(connection.execute(
        "SELECT COALESCE(MAX(version_no),0)+1 FROM report_versions WHERE report_id=?",
        (row["report_id"],),
    ).fetchone()[0])
    connection.execute(
        """UPDATE report_versions SET status='superseded',superseded_at=?
        WHERE report_id=? AND status='published'""", (now, row["report_id"])
    )
    connection.execute(
        """UPDATE report_versions SET status='published',version_no=?,published_at=?
        WHERE report_version_id=?""", (version_no, now, version_id)
    )
    connection.execute(
        """UPDATE reports SET current_published_version_id=?,updated_at=? WHERE report_id=?""",
        (version_id, now, row["report_id"]),
    )
    connection.execute(
        "INSERT INTO report_access_logs VALUES(?,?,?,?,?,?,?)",
        (uuid.uuid4().hex, row["report_id"], version_id, "publish", reviewer, "{}", now),
    )
    return version_no


def finish_report_job(
    job_id: str,
    ai_analysis: dict[str, Any],
    final_report: dict[str, Any],
    *,
    model_name: str,
    generation_method: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    note: str = "",
) -> dict[str, Any]:
    now = time.time()
    with _LOCK, _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            """SELECT j.*,rv.created_by FROM report_generation_jobs j
            JOIN report_versions rv ON rv.report_version_id=j.report_version_id
            WHERE j.job_id=?""", (job_id,)
        ).fetchone()
        if not row or row["status"] != "running":
            raise RuntimeError("报告生成任务状态已变更")
        connection.execute(
            """UPDATE report_versions SET ai_analysis_json=?,final_report_json=?,
            model_name=?,generation_method=? WHERE report_version_id=?""",
            (
                _canonical_json(ai_analysis), _canonical_json(final_report), model_name,
                generation_method, row["report_version_id"],
            ),
        )
        connection.execute(
            """UPDATE report_generation_jobs SET status='succeeded',response_json=?,error=?,
            input_tokens=?,output_tokens=?,finished_at=? WHERE job_id=?""",
            (
                _canonical_json(ai_analysis), note, input_tokens, output_tokens, now, job_id,
            ),
        )
        version_no = None
        if row["auto_publish"]:
            version_no = _publish_version(
                connection, row["report_version_id"], row["created_by"], now
            )
    return {"job_id": job_id, "status": "succeeded", "version_no": version_no}


def fail_report_job(job_id: str, error: str) -> None:
    with _LOCK, _connect() as connection:
        connection.execute(
            """UPDATE report_generation_jobs SET status='failed',error=?,finished_at=?
            WHERE job_id=? AND status='running'""", (error[:2000], time.time(), job_id)
        )


def get_report_job(job_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            """SELECT j.*,rv.report_id,rv.task_id,rv.status AS report_status,rv.version_no
            FROM report_generation_jobs j JOIN report_versions rv
            ON rv.report_version_id=j.report_version_id WHERE j.job_id=?""", (job_id,)
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["request"] = _json_value(item.pop("request_json"))
    item["response"] = _json_value(item.pop("response_json"))
    item["auto_publish"] = bool(item["auto_publish"])
    item["generation_attempts"] = list_report_generation_attempts(job_id)
    return item


def publish_report_version(report_id: str, version_id: str, reviewer: str) -> dict[str, Any]:
    with _LOCK, _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            """SELECT * FROM report_versions WHERE report_id=? AND report_version_id=?""",
            (report_id, version_id),
        ).fetchone()
        if not row:
            raise RuntimeError("报告版本不存在")
        _publish_version(connection, version_id, reviewer, time.time())
    return get_report_version(report_id, version_id) or {}


def void_report_version(
    report_id: str, version_id: str, reviewer: str, reason: str
) -> dict[str, Any]:
    if not reason.strip():
        raise RuntimeError("作废原因不能为空")
    now = time.time()
    with _LOCK, _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM report_versions WHERE report_id=? AND report_version_id=?",
            (report_id, version_id),
        ).fetchone()
        if not row or row["status"] not in {"published", "superseded"}:
            raise RuntimeError("只能作废已发布的报告")
        connection.execute(
            """UPDATE report_versions SET status='voided',voided_at=?,voided_by=?,void_reason=?
            WHERE report_version_id=?""", (now, reviewer, reason.strip(), version_id)
        )
        connection.execute(
            """UPDATE reports SET current_published_version_id=NULL,updated_at=?
            WHERE report_id=? AND current_published_version_id=?""", (now, report_id, version_id)
        )
        connection.execute(
            "INSERT INTO report_access_logs VALUES(?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, report_id, version_id, "void", reviewer,
             _canonical_json({"reason": reason.strip()}), now),
        )
    return get_report_version(report_id, version_id) or {}


def delete_draft_report_version(report_id: str, version_id: str) -> bool:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            """SELECT rv.status,j.status AS job_status FROM report_versions rv
            LEFT JOIN report_generation_jobs j ON j.report_version_id=rv.report_version_id
            WHERE rv.report_id=? AND rv.report_version_id=?""", (report_id, version_id)
        ).fetchone()
        if not row:
            return False
        if row["status"] != "draft" or row["job_status"] in {"pending", "running"}:
            raise RuntimeError("只能删除未在生成的草稿")
        connection.execute("DELETE FROM report_versions WHERE report_version_id=?", (version_id,))
        connection.execute("UPDATE reports SET updated_at=? WHERE report_id=?", (time.time(), report_id))
        return True


def list_report_center(
    *, keyword: str = "", process: str = "", status: str = "",
    template_id: str = "", page: int = 1, page_size: int = 20,
) -> dict[str, Any]:
    filters: list[str] = []
    values: list[Any] = []
    if process:
        filters.append("c.process=?")
        values.append(process)
    if status:
        filters.append("rv.status=?")
        values.append(status)
    if keyword:
        filters.append("(c.case_id LIKE ? OR c.product_name LIKE ? OR c.product_code LIKE ? OR c.institution_name LIKE ?)")
        values.extend([f"%{keyword}%"] * 4)
    if template_id:
        filters.append("tv.template_id=?")
        values.append(template_id)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    version_expr = "COALESCE(r.current_published_version_id,(SELECT rv2.report_version_id FROM report_versions rv2 WHERE rv2.report_id=r.report_id ORDER BY rv2.created_at DESC LIMIT 1))"
    base = f"""FROM reports r JOIN review_cases c ON c.case_id=r.case_id
        LEFT JOIN report_versions rv ON rv.report_version_id={version_expr}
        LEFT JOIN report_template_versions tv ON tv.template_version_id=rv.template_version_id
        LEFT JOIN report_templates rt ON rt.template_id=tv.template_id
        LEFT JOIN report_generation_jobs j ON j.job_id=(SELECT j2.job_id FROM report_generation_jobs j2 WHERE j2.report_version_id=rv.report_version_id ORDER BY j2.created_at DESC LIMIT 1)
        {where}"""
    with _LOCK, _connect() as connection:
        total = int(connection.execute(f"SELECT COUNT(*) {base}", values).fetchone()[0])
        rows = connection.execute(
            f"""SELECT r.*,c.process,c.product_name,c.product_code,c.institution_name,c.reviewer,
            rv.report_version_id,rv.task_id,rv.version_no,rv.status,rv.generation_method,
            rv.created_at AS version_created_at,rv.published_at,j.job_id,j.status AS job_status,
            tv.template_id,rv.template_version_id,rt.name AS template_name,tv.version_no AS template_version_no
            {base} ORDER BY r.updated_at DESC LIMIT ? OFFSET ?""",
            [*values, page_size, (page - 1) * page_size],
        ).fetchall()
    return {"items": [dict(row) for row in rows], "total": total, "page": page, "page_size": page_size}


def get_logical_report(report_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        report = connection.execute(
            """SELECT r.*,c.process,c.product_name,c.product_code,c.institution_name,
            c.submission_no,c.reviewer FROM reports r JOIN review_cases c ON c.case_id=r.case_id
            WHERE r.report_id=?""", (report_id,)
        ).fetchone()
        versions = connection.execute(
            """SELECT rv.*,j.job_id,j.status AS job_status,j.error AS job_error,
            j.auto_publish,j.attempt_count,tv.template_id,rt.name AS template_name,
            tv.version_no AS template_version_no,rc.context_sha256
            FROM report_versions rv
            LEFT JOIN report_generation_jobs j ON j.job_id=(SELECT j2.job_id
                FROM report_generation_jobs j2 WHERE j2.report_version_id=rv.report_version_id
                ORDER BY j2.created_at DESC LIMIT 1)
            LEFT JOIN report_template_versions tv ON tv.template_version_id=rv.template_version_id
            LEFT JOIN report_templates rt ON rt.template_id=tv.template_id
            LEFT JOIN report_render_contexts rc ON rc.render_context_id=rv.render_context_id
            WHERE rv.report_id=? ORDER BY COALESCE(rv.version_no,2147483647) DESC,rv.created_at DESC""",
            (report_id,),
        ).fetchall()
    if not report:
        return None
    item = dict(report)
    item["versions"] = [_version_view(row) for row in versions]
    return item


def get_report_version(report_id: str, version_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            """SELECT rv.*,j.job_id,j.status AS job_status,j.error AS job_error,
            j.auto_publish,j.attempt_count,tv.template_id,rt.name AS template_name,
            tv.version_no AS template_version_no,rc.context_sha256
            FROM report_versions rv
            LEFT JOIN report_generation_jobs j ON j.job_id=(SELECT j2.job_id
                FROM report_generation_jobs j2 WHERE j2.report_version_id=rv.report_version_id
                ORDER BY j2.created_at DESC LIMIT 1)
            LEFT JOIN report_template_versions tv ON tv.template_version_id=rv.template_version_id
            LEFT JOIN report_templates rt ON rt.template_id=tv.template_id
            LEFT JOIN report_render_contexts rc ON rc.render_context_id=rv.render_context_id
            WHERE rv.report_id=? AND rv.report_version_id=?""",
            (report_id, version_id),
        ).fetchone()
    return _version_view(row)


def log_report_access(
    report_id: str, version_id: str | None, action: str, operator: str = "", detail: dict[str, Any] | None = None
) -> None:
    with _LOCK, _connect() as connection:
        connection.execute(
            "INSERT INTO report_access_logs VALUES(?,?,?,?,?,?,?)",
            (
                uuid.uuid4().hex, report_id, version_id, action, operator,
                _canonical_json(detail or {}), time.time(),
            ),
        )


def list_reports(case_id: str) -> list[dict[str, Any]]:
    """Compatibility view used by the existing case workspace."""
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            """SELECT rv.*,r.case_id FROM report_versions rv JOIN reports r
            ON r.report_id=rv.report_id WHERE r.case_id=?
            AND rv.status IN ('published','superseded') ORDER BY rv.version_no DESC""",
            (case_id,),
        ).fetchall()
    return [
        {
            "report_id": row["report_version_id"], "logical_report_id": row["report_id"],
            "case_id": row["case_id"], "task_id": row["task_id"],
            "report_version": row["version_no"],
            "report": _json_value(row["final_report_json"]),
            "generated_by": row["created_by"], "generated_at": row["published_at"],
            "generation_method": row["generation_method"],
        }
        for row in rows
    ]


def get_report(case_id: str, report_id: str) -> dict[str, Any] | None:
    """Compatibility lookup where report_id is the immutable version identifier."""
    with _LOCK, _connect() as connection:
        row = connection.execute(
            """SELECT rv.*,r.case_id FROM report_versions rv JOIN reports r
            ON r.report_id=rv.report_id WHERE r.case_id=? AND rv.report_version_id=?
            AND rv.status IN ('published','superseded')""",
            (case_id, report_id),
        ).fetchone()
    if not row:
        return None
    report = _json_value(row["final_report_json"])
    report.update({
        "report_id": row["report_version_id"],
        "report_version": row["version_no"],
        "generated_by": row["created_by"],
        "generated_at": row["published_at"],
    })
    return {
        "report_id": row["report_version_id"], "logical_report_id": row["report_id"],
        "case_id": row["case_id"], "task_id": row["task_id"],
        "report_version": row["version_no"], "report": report,
        "generated_by": row["created_by"], "generated_at": row["published_at"],
        "generation_method": row["generation_method"],
    }
