from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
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
            CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, event_id);
            CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
            CREATE INDEX IF NOT EXISTS idx_cases_updated ON review_cases(updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_cases_filters ON review_cases(process, workflow_status, overall_risk);
            CREATE INDEX IF NOT EXISTS idx_runs_case ON case_runs(case_id, run_no DESC);
            CREATE INDEX IF NOT EXISTS idx_dispositions_task ON issue_dispositions(task_id);
            CREATE INDEX IF NOT EXISTS idx_history_task ON disposition_history(task_id, created_at);
            """
        )
        snapshot_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(snapshots)").fetchall()
        }
        if "review_mode" not in snapshot_columns:
            connection.execute(
                "ALTER TABLE snapshots ADD COLUMN review_mode TEXT NOT NULL DEFAULT 'all'"
            )
        _backfill_review_cases(connection)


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
        return cursor.rowcount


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


def get_case(case_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            """SELECT review_cases.*,tasks.status AS execution_status,tasks.snapshot_id,
            tasks.started_at,tasks.finished_at,tasks.error
            FROM review_cases LEFT JOIN tasks ON tasks.task_id=review_cases.latest_task_id
            WHERE review_cases.case_id=?""",
            (case_id,),
        ).fetchone()
    if not row:
        return None
    result = dict(row)
    result["metadata"] = json.loads(result.pop("metadata_json") or "{}")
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
            f"""SELECT c.*,t.status AS execution_status,t.started_at,t.finished_at,t.error,
            (SELECT COUNT(*) FROM case_runs r WHERE r.case_id=c.case_id) AS run_count,
            (SELECT COUNT(*) FROM review_reports p WHERE p.case_id=c.case_id) AS report_count,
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
            t.started_at,t.finished_at,t.error,p.report_id,p.report_version,p.generated_at
            FROM case_runs r JOIN tasks t ON t.task_id=r.task_id
            LEFT JOIN review_reports p ON p.task_id=r.task_id
            WHERE r.case_id=? ORDER BY r.run_no DESC""",
            (case_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def case_contains_task(case_id: str, task_id: str) -> bool:
    with _LOCK, _connect() as connection:
        return connection.execute(
            "SELECT 1 FROM case_runs WHERE case_id=? AND task_id=?", (case_id, task_id)
        ).fetchone() is not None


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
            "SELECT * FROM review_reports WHERE task_id=?", (task_id,)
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


def create_report(case_id: str, task_id: str, report: dict[str, Any], reviewer: str) -> dict[str, Any]:
    now = time.time()
    with _LOCK, _connect() as connection:
        existing = connection.execute(
            "SELECT * FROM review_reports WHERE task_id=?", (task_id,)
        ).fetchone()
        if existing:
            return _report_view(existing)
        version = int(
            connection.execute(
                "SELECT COALESCE(MAX(report_version),0)+1 FROM review_reports WHERE case_id=?",
                (case_id,),
            ).fetchone()[0]
        )
        report_id = uuid.uuid4().hex
        report["report_id"] = report_id
        report["report_version"] = version
        report["generated_by"] = reviewer
        report["generated_at"] = now
        connection.execute(
            "INSERT INTO review_reports VALUES(?,?,?,?,?,?,?)",
            (report_id, case_id, task_id, version, json.dumps(report, ensure_ascii=False), reviewer, now),
        )
        connection.execute(
            """UPDATE review_cases SET workflow_status='completed',reviewer=?,closed_at=?,updated_at=?
            WHERE case_id=? AND latest_task_id=?""",
            (reviewer, now, now, case_id, task_id),
        )
        row = connection.execute(
            "SELECT * FROM review_reports WHERE report_id=?", (report_id,)
        ).fetchone()
    return _report_view(row)


def _report_view(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["report"] = json.loads(item.pop("report_json"))
    return item


def list_reports(case_id: str) -> list[dict[str, Any]]:
    with _LOCK, _connect() as connection:
        rows = connection.execute(
            "SELECT * FROM review_reports WHERE case_id=? ORDER BY report_version DESC", (case_id,)
        ).fetchall()
    return [_report_view(row) for row in rows]


def get_report(case_id: str, report_id: str) -> dict[str, Any] | None:
    with _LOCK, _connect() as connection:
        row = connection.execute(
            "SELECT * FROM review_reports WHERE case_id=? AND report_id=?", (case_id, report_id)
        ).fetchone()
    return _report_view(row) if row else None
