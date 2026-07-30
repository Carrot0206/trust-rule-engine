from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from copy import deepcopy
from typing import Any

from .metric_registry import METRIC_BY_CODE
from .rule_library import PROCESS_LABELS
from ..storage import database


REPORT_TYPE = "single_case_review"
TEMPLATE_SCHEMA_VERSION = "ReportTemplateSchemaV1"
VARIABLE_SCHEMA_VERSION = "ReportVariableSchemaV1"
SUPPORTED_PROCESSES = tuple(PROCESS_LABELS)
SECTION_TYPES = {
    "title", "fact_table", "metric_grid", "text", "ai_narrative",
    "issue_list", "incomplete_list", "comments",
}
DISPLAY_CONDITIONS = {"always", "non_empty", "has_items"}
BINDABLE_METRICS = (
    "review.ai_issue_count",
    "review.confirmed_issue_count",
    "review.adoption_rate",
    "review.ignored_rate",
    "review.false_positive_rate",
    "review.manual_issue_count",
    "review.incomplete_rate",
)
INTERPOLATION_RE = re.compile(r"{{\s*([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)\s*}}")
ANY_INTERPOLATION_RE = re.compile(r"{{(.*?)}}")


VARIABLES: tuple[dict[str, Any], ...] = (
    {"code": "case.case_id", "name": "案件ID", "category": "案件", "value_type": "string", "required": True},
    {"code": "case.process", "name": "登记流程编码", "category": "案件", "value_type": "string", "required": True},
    {"code": "case.process_name", "name": "登记流程", "category": "案件", "value_type": "string", "required": True},
    {"code": "case.product_code", "name": "产品编号", "category": "案件", "value_type": "string", "required": False},
    {"code": "case.product_name", "name": "产品名称", "category": "案件", "value_type": "string", "required": True},
    {"code": "case.institution_code", "name": "机构编号", "category": "案件", "value_type": "string", "required": False},
    {"code": "case.institution_name", "name": "申报机构", "category": "案件", "value_type": "string", "required": False},
    {"code": "case.submission_no", "name": "申请编号", "category": "案件", "value_type": "string", "required": False},
    {"code": "case.created_at", "name": "案件创建时间", "category": "案件", "value_type": "datetime", "required": True},
    {"code": "run.task_id", "name": "任务ID", "category": "运行", "value_type": "string", "required": True},
    {"code": "run.review_mode", "name": "审核模式", "category": "运行", "value_type": "string", "required": True},
    {"code": "run.total_rules", "name": "规则数量", "category": "运行", "value_type": "number", "required": True},
    {"code": "run.started_at", "name": "执行开始时间", "category": "运行", "value_type": "datetime", "required": False},
    {"code": "run.finished_at", "name": "执行结束时间", "category": "运行", "value_type": "datetime", "required": False},
    {"code": "run.duration_seconds", "name": "AI执行时长", "category": "运行", "value_type": "number", "required": False},
    {"code": "review.conclusion", "name": "总体结论", "category": "审查", "value_type": "string", "required": True},
    {"code": "review.overall_risk", "name": "总体风险", "category": "审查", "value_type": "string", "required": True},
    {"code": "review.reviewer", "name": "审查员", "category": "审查", "value_type": "string", "required": False},
    {"code": "review.generated_at", "name": "报告生成时间", "category": "审查", "value_type": "datetime", "required": True},
    {"code": "review.ai_issue_count", "name": "AI提示数", "category": "审查", "value_type": "number", "required": True},
    {"code": "review.confirmed_issue_count", "name": "人工确认问题数", "category": "审查", "value_type": "number", "required": True},
    {"code": "review.disposed_count", "name": "已处置提示数", "category": "审查", "value_type": "number", "required": True},
    {"code": "review.incomplete_count", "name": "未完整判断数", "category": "审查", "value_type": "number", "required": True},
    {"code": "comments.standard_comment", "name": "标准化意见", "category": "审查意见", "value_type": "string", "required": False},
    {"code": "comments.custom_comment", "name": "自主意见", "category": "审查意见", "value_type": "string", "required": False},
    {"code": "comments.incomplete_acknowledgement", "name": "未完整判断说明", "category": "审查意见", "value_type": "string", "required": False},
    {"code": "ai_analysis.executive_summary", "name": "AI执行摘要", "category": "AI分析", "value_type": "string", "required": False},
    {"code": "ai_analysis.risk_overview", "name": "AI风险概括", "category": "AI分析", "value_type": "string", "required": False},
    {"code": "ai_analysis.key_risks", "name": "AI关键风险", "category": "AI分析", "value_type": "collection", "required": False},
    {"code": "ai_analysis.incomplete_analysis", "name": "AI未完整判断分析", "category": "AI分析", "value_type": "object", "required": False},
    {"code": "ai_analysis.remediation_suggestions", "name": "AI整改建议", "category": "AI分析", "value_type": "collection", "required": False},
    {"code": "issues.confirmed", "name": "人工确认问题", "category": "问题集合", "value_type": "collection", "required": False},
    {"code": "issues.excluded", "name": "未采纳AI提示", "category": "问题集合", "value_type": "collection", "required": False},
    {"code": "issues.pending", "name": "待处置AI提示", "category": "问题集合", "value_type": "collection", "required": False},
    {"code": "issues.manual", "name": "人工新增问题", "category": "问题集合", "value_type": "collection", "required": False},
    {"code": "issues.incomplete", "name": "未完整判断规则", "category": "问题集合", "value_type": "collection", "required": False},
)
VARIABLE_BY_CODE = {item["code"]: item for item in VARIABLES}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def default_template_definition(process: str) -> dict[str, Any]:
    process_name = PROCESS_LABELS.get(process, process)
    return {
        "schema_version": TEMPLATE_SCHEMA_VERSION,
        "name": f"{process_name}单案件审核报告",
        "sections": [
            {
                "section_id": "report-title", "title": "信托产品登记审核报告",
                "type": "title", "enabled": True, "show_when": "always",
                "config": {"title": "信托产品登记审核报告", "subtitle": "{{case.process_name}} · {{case.product_name}}"},
            },
            {
                "section_id": "facts", "title": "案件与审查信息",
                "type": "fact_table", "enabled": True, "show_when": "always",
                "config": {"fields": [
                    {"label": "产品名称", "variable": "case.product_name", "required": True},
                    {"label": "产品编号", "variable": "case.product_code", "required": False},
                    {"label": "申报机构", "variable": "case.institution_name", "required": False},
                    {"label": "申请编号", "variable": "case.submission_no", "required": False},
                    {"label": "登记流程", "variable": "case.process_name", "required": True},
                    {"label": "任务ID", "variable": "run.task_id", "required": True},
                    {"label": "总体结论", "variable": "review.conclusion", "required": True},
                    {"label": "总体风险", "variable": "review.overall_risk", "required": True},
                    {"label": "审查员", "variable": "review.reviewer", "required": False},
                ]},
            },
            {
                "section_id": "metrics", "title": "审核统计",
                "type": "metric_grid", "enabled": True, "show_when": "always",
                "config": {"metrics": list(BINDABLE_METRICS)},
            },
            {
                "section_id": "executive-summary", "title": "执行摘要",
                "type": "ai_narrative", "enabled": True, "show_when": "non_empty",
                "config": {"variable": "ai_analysis.executive_summary"},
            },
            {
                "section_id": "key-risks", "title": "关键风险分析",
                "type": "ai_narrative", "enabled": True, "show_when": "has_items",
                "config": {"variable": "ai_analysis.key_risks"},
            },
            {
                "section_id": "confirmed-issues", "title": "人工确认问题",
                "type": "issue_list", "enabled": True, "show_when": "has_items",
                "config": {"collection": "issues.confirmed", "show_details": True},
            },
            {
                "section_id": "excluded-issues", "title": "未采纳的AI提示",
                "type": "issue_list", "enabled": True, "show_when": "has_items",
                "config": {"collection": "issues.excluded", "show_details": True},
            },
            {
                "section_id": "pending-issues", "title": "待人工处置的AI提示",
                "type": "issue_list", "enabled": True, "show_when": "has_items",
                "config": {"collection": "issues.pending", "show_details": True},
            },
            {
                "section_id": "incomplete", "title": "未完整判断事项",
                "type": "incomplete_list", "enabled": True, "show_when": "has_items",
                "config": {"collection": "issues.incomplete"},
            },
            {
                "section_id": "comments", "title": "审查意见",
                "type": "comments", "enabled": True, "show_when": "non_empty",
                "config": {"fields": [
                    "comments.standard_comment", "comments.custom_comment",
                    "comments.incomplete_acknowledgement",
                ]},
            },
            {
                "section_id": "remediation", "title": "整改建议",
                "type": "ai_narrative", "enabled": True, "show_when": "has_items",
                "config": {"variable": "ai_analysis.remediation_suggestions"},
            },
        ],
    }


def seed_default_templates(connection: sqlite3.Connection) -> None:
    now = time.time()
    for process in SUPPORTED_PROCESSES:
        template_id = f"system-template-{process}"
        version_id = f"system-template-version-{process}-v1"
        definition = default_template_definition(process)
        connection.execute(
            """INSERT OR IGNORE INTO report_templates(
            template_id,template_code,name,report_type,process,status,created_by,created_at,updated_at
            ) VALUES(?,?,?,?,?,'active','system',?,?)""",
            (template_id, f"SYS-{process.upper().replace('_', '-')}", definition["name"], REPORT_TYPE, process, now, now),
        )
        connection.execute(
            """INSERT OR IGNORE INTO report_template_versions(
            template_version_id,template_id,version_no,status,schema_version,definition_json,
            lock_version,created_by,created_at,published_at
            ) VALUES(?,?,1,'published',?,?,1,'system',?,?)""",
            (version_id, template_id, TEMPLATE_SCHEMA_VERSION, _canonical_json(definition), now, now),
        )
        connection.execute(
            """INSERT OR IGNORE INTO report_template_defaults(
            report_type,process,template_version_id,updated_by,updated_at
            ) VALUES(?,?,?,?,?)""",
            (REPORT_TYPE, process, version_id, "system", now),
        )


def variable_catalog(process: str = "", report_type: str = REPORT_TYPE) -> dict[str, Any]:
    if report_type != REPORT_TYPE:
        raise ValueError("第一版仅支持单案件审核报告")
    if process and process not in SUPPORTED_PROCESSES:
        raise ValueError("不支持的登记流程")
    metrics = []
    for code in BINDABLE_METRICS:
        definition = METRIC_BY_CODE[code].as_dict()
        metrics.append({**definition, "code": f"metrics.{code}", "metric_code": code, "category": "指标", "value_type": "metric"})
    return {
        "schema_version": VARIABLE_SCHEMA_VERSION,
        "report_type": report_type,
        "process": process,
        "variables": [dict(item) for item in VARIABLES],
        "metrics": metrics,
    }


def _bound_variables(section: dict[str, Any]) -> list[tuple[str, bool, str]]:
    config = section.get("config") or {}
    section_type = section.get("type")
    bindings: list[tuple[str, bool, str]] = []
    if section_type == "fact_table":
        for index, field in enumerate(config.get("fields") or []):
            if isinstance(field, dict):
                bindings.append((str(field.get("variable") or ""), bool(field.get("required")), f"config.fields.{index}.variable"))
    elif section_type == "metric_grid":
        for index, code in enumerate(config.get("metrics") or []):
            bindings.append((f"metrics.{code}", False, f"config.metrics.{index}"))
    elif section_type in {"ai_narrative"}:
        bindings.append((str(config.get("variable") or ""), False, "config.variable"))
    elif section_type in {"issue_list", "incomplete_list"}:
        bindings.append((str(config.get("collection") or ""), False, "config.collection"))
    elif section_type == "comments":
        for index, code in enumerate(config.get("fields") or []):
            bindings.append((str(code), False, f"config.fields.{index}"))
    for key in ("title", "subtitle", "content"):
        value = config.get(key)
        if isinstance(value, str):
            for match in ANY_INTERPOLATION_RE.finditer(value):
                bindings.append((match.group(1).strip(), False, f"config.{key}"))
    return bindings


def validate_template(definition: Any, process: str, report_type: str = REPORT_TYPE) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    if report_type != REPORT_TYPE:
        errors.append({"path": "report_type", "message": "第一版仅支持单案件审核报告"})
    if process not in SUPPORTED_PROCESSES:
        errors.append({"path": "process", "message": "登记流程不受支持"})
    if not isinstance(definition, dict):
        return {"valid": False, "errors": [{"path": "definition", "message": "模板必须是JSON对象"}]}
    if definition.get("schema_version") != TEMPLATE_SCHEMA_VERSION:
        errors.append({"path": "schema_version", "message": f"必须为 {TEMPLATE_SCHEMA_VERSION}"})
    sections = definition.get("sections")
    if not isinstance(sections, list) or not sections:
        errors.append({"path": "sections", "message": "模板至少包含一个章节"})
        sections = []
    seen: set[str] = set()
    for index, section in enumerate(sections):
        path = f"sections.{index}"
        if not isinstance(section, dict):
            errors.append({"path": path, "message": "章节必须是JSON对象"})
            continue
        section_id = str(section.get("section_id") or "").strip()
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,63}", section_id):
            errors.append({"path": f"{path}.section_id", "message": "章节ID须为2-64位小写字母、数字或连字符"})
        elif section_id in seen:
            errors.append({"path": f"{path}.section_id", "message": "章节ID不能重复"})
        seen.add(section_id)
        if section.get("type") not in SECTION_TYPES:
            errors.append({"path": f"{path}.type", "message": "不支持的章节类型"})
        if section.get("show_when", "always") not in DISPLAY_CONDITIONS:
            errors.append({"path": f"{path}.show_when", "message": "不支持的显示条件"})
        if not isinstance(section.get("enabled", True), bool):
            errors.append({"path": f"{path}.enabled", "message": "启用状态必须是布尔值"})
        if not isinstance(section.get("config", {}), dict):
            errors.append({"path": f"{path}.config", "message": "章节配置必须是JSON对象"})
            continue
        config = section.get("config") or {}
        if section.get("type") == "text" and re.search(r"<\s*/?\s*[a-z][^>]*>", str(config.get("content") or ""), re.IGNORECASE):
            errors.append({"path": f"{path}.config.content", "message": "固定文本不允许包含HTML标签"})
        for code, _, binding_path in _bound_variables(section):
            if not code:
                errors.append({"path": f"{path}.{binding_path}", "message": "变量不能为空"})
            elif code.startswith("metrics."):
                metric_code = code.removeprefix("metrics.")
                if metric_code not in BINDABLE_METRICS:
                    errors.append({"path": f"{path}.{binding_path}", "message": "该指标不适用于单案件报告"})
            elif code not in VARIABLE_BY_CODE:
                errors.append({"path": f"{path}.{binding_path}", "message": f"未知变量：{code}"})
            else:
                value_type = VARIABLE_BY_CODE[code]["value_type"]
                section_type = section.get("type")
                if section_type == "fact_table" and value_type in {"collection", "object"}:
                    errors.append({"path": f"{path}.{binding_path}", "message": "事实表格只能绑定标量变量"})
                if section_type == "issue_list" and (value_type != "collection" or not code.startswith("issues.")):
                    errors.append({"path": f"{path}.{binding_path}", "message": "问题清单必须绑定问题集合变量"})
                if section_type == "incomplete_list" and code != "issues.incomplete":
                    errors.append({"path": f"{path}.{binding_path}", "message": "未完整判断章节必须绑定 issues.incomplete"})
                if section_type == "comments" and not code.startswith("comments."):
                    errors.append({"path": f"{path}.{binding_path}", "message": "审查意见章节只能绑定 comments.* 变量"})
                if section_type == "ai_narrative" and not code.startswith("ai_analysis."):
                    errors.append({"path": f"{path}.{binding_path}", "message": "AI分析章节只能绑定 ai_analysis.* 变量"})
        for key in ("title", "subtitle", "content"):
            text = (section.get("config") or {}).get(key)
            if isinstance(text, str):
                valid_spans = {match.span() for match in INTERPOLATION_RE.finditer(text)}
                for match in ANY_INTERPOLATION_RE.finditer(text):
                    if match.span() not in valid_spans:
                        errors.append({"path": f"{path}.config.{key}", "message": f"非法变量表达式：{{{{{match.group(1)}}}}}"})
    return {"valid": not errors, "errors": errors}


def _value_at(snapshot: dict[str, Any], code: str, reviewer: str, generated_at: float) -> Any:
    case = snapshot.get("case") or {}
    run = snapshot.get("run") or {}
    statistics = snapshot.get("statistics") or {}
    comments = snapshot.get("comments") or {}
    started = run.get("started_at")
    finished = run.get("finished_at")
    direct = {
        **{f"case.{key}": value for key, value in case.items()},
        "case.process_name": PROCESS_LABELS.get(str(case.get("process") or ""), case.get("process") or ""),
        **{f"run.{key}": value for key, value in run.items()},
        "run.duration_seconds": (float(finished) - float(started)) if started is not None and finished is not None else None,
        "review.conclusion": snapshot.get("conclusion"),
        "review.overall_risk": snapshot.get("overall_risk"),
        "review.reviewer": reviewer or comments.get("reviewer") or "",
        "review.generated_at": generated_at,
        "review.ai_issue_count": statistics.get("ai_issue_count", 0),
        "review.confirmed_issue_count": statistics.get("confirmed_issue_count", 0),
        "review.disposed_count": statistics.get("disposed_count", 0),
        "review.incomplete_count": statistics.get("incomplete_count", 0),
        **{f"comments.{key}": comments.get(key, "") for key in ("standard_comment", "custom_comment", "incomplete_acknowledgement")},
    }
    return direct.get(code)


def _issue_collections(snapshot: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    issues = snapshot.get("issues") or []
    confirmed = [item for item in issues if item.get("source") == "manual" or (item.get("disposition") or {}).get("status") == "adopted"]
    excluded = [item for item in issues if (item.get("disposition") or {}).get("status") in {"ignored", "false_positive"}]
    pending = [item for item in issues if item.get("source") == "ai" and not item.get("disposition")]
    manual = [item for item in issues if item.get("source") == "manual"]
    return {
        "issues.confirmed": confirmed, "issues.excluded": excluded,
        "issues.pending": pending, "issues.manual": manual,
        "issues.incomplete": snapshot.get("incomplete_results") or [],
    }


def resolve_render_context(
    snapshot: dict[str, Any], definition: dict[str, Any], reviewer: str, generated_at: float | None = None
) -> dict[str, Any]:
    generated_at = generated_at or time.time()
    validation = validate_template(definition, str((snapshot.get("case") or {}).get("process") or ""))
    if not validation["valid"]:
        raise ValueError("模板校验失败：" + "；".join(item["message"] for item in validation["errors"][:5]))
    variables: dict[str, Any] = {}
    for item in VARIABLES:
        code = item["code"]
        if code.startswith("ai_analysis."):
            continue
        variables[code] = _value_at(snapshot, code, reviewer, generated_at)
    variables.update(_issue_collections(snapshot))
    statistics = snapshot.get("statistics") or {}
    disposed = int(statistics.get("disposed_count") or 0)
    total_rules = int((snapshot.get("run") or {}).get("total_rules") or 0)
    metric_parts: dict[str, tuple[Any, int | None, int | None, int | None]] = {
        "review.ai_issue_count": (int(statistics.get("ai_issue_count") or 0), None, None, int(statistics.get("ai_issue_count") or 0)),
        "review.confirmed_issue_count": (int(statistics.get("confirmed_issue_count") or 0), None, None, int(statistics.get("confirmed_issue_count") or 0)),
        "review.adoption_rate": (None if disposed == 0 else round((int(statistics.get("confirmed_issue_count") or 0) - int(statistics.get("manual_issue_count") or 0)) * 100 / disposed, 2), int(statistics.get("confirmed_issue_count") or 0) - int(statistics.get("manual_issue_count") or 0), disposed, disposed),
        "review.ignored_rate": (None if disposed == 0 else round(int(statistics.get("ignored_issue_count") or 0) * 100 / disposed, 2), int(statistics.get("ignored_issue_count") or 0), disposed, disposed),
        "review.false_positive_rate": (None if disposed == 0 else round(int(statistics.get("false_positive_count") or 0) * 100 / disposed, 2), int(statistics.get("false_positive_count") or 0), disposed, disposed),
        "review.manual_issue_count": (int(statistics.get("manual_issue_count") or 0), None, None, int(statistics.get("manual_issue_count") or 0)),
        "review.incomplete_rate": (None if total_rules == 0 else round(int(statistics.get("incomplete_count") or 0) * 100 / total_rules, 2), int(statistics.get("incomplete_count") or 0), total_rules, total_rules),
    }
    metrics: dict[str, Any] = {}
    for code in BINDABLE_METRICS:
        metric = METRIC_BY_CODE[code]
        value, numerator, denominator, sample_count = metric_parts[code]
        metrics[code] = {
            "code": code, "name": metric.name, "value": value, "unit": metric.unit,
            "numerator": numerator, "denominator": denominator,
            "sample_count": sample_count, "definition_version": metric.version,
        }
    for section in definition.get("sections") or []:
        for code, required, _ in _bound_variables(section):
            if required and not code.startswith("metrics.") and variables.get(code) in (None, ""):
                raise RuntimeError(f"模板必填变量缺失：{code}")
    return {
        "variable_schema_version": VARIABLE_SCHEMA_VERSION,
        "variables": variables,
        "metrics": metrics,
        "generated_at": generated_at,
    }


def insert_render_context(
    connection: sqlite3.Connection, snapshot_id: str, template_version_id: str,
    snapshot: dict[str, Any], definition: dict[str, Any], reviewer: str, now: float,
) -> tuple[str, dict[str, Any], str]:
    context = resolve_render_context(snapshot, definition, reviewer, now)
    digest = hashlib.sha256(_canonical_json(context).encode("utf-8")).hexdigest()
    existing = connection.execute(
        """SELECT render_context_id FROM report_render_contexts
        WHERE snapshot_id=? AND template_version_id=? AND context_sha256=?""",
        (snapshot_id, template_version_id, digest),
    ).fetchone()
    if existing:
        return str(existing["render_context_id"]), context, digest
    context_id = uuid.uuid4().hex
    connection.execute(
        """INSERT INTO report_render_contexts(
        render_context_id,snapshot_id,template_version_id,variable_schema_version,
        variables_json,metrics_json,context_sha256,created_at
        ) VALUES(?,?,?,?,?,?,?,?)""",
        (context_id, snapshot_id, template_version_id, VARIABLE_SCHEMA_VERSION,
         _canonical_json(context["variables"]), _canonical_json(context["metrics"]), digest, now),
    )
    return context_id, context, digest


def _version_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    item = dict(row)
    item["definition"] = json.loads(item.pop("definition_json") or "{}")
    item["is_default"] = bool(item.get("is_default", 0))
    return item


def get_template_version(
    template_version_id: str, *, connection: sqlite3.Connection | None = None
) -> dict[str, Any] | None:
    query = """SELECT v.*,t.template_code,t.name AS template_name,t.report_type,t.process,t.status AS template_status,
        CASE WHEN d.template_version_id=v.template_version_id THEN 1 ELSE 0 END AS is_default
        FROM report_template_versions v JOIN report_templates t ON t.template_id=v.template_id
        LEFT JOIN report_template_defaults d ON d.report_type=t.report_type AND d.process=t.process
        WHERE v.template_version_id=?"""
    if connection is not None:
        return _version_dict(connection.execute(query, (template_version_id,)).fetchone())
    with database.read_connection() as db:
        return _version_dict(db.execute(query, (template_version_id,)).fetchone())


def get_default_template(process: str, *, connection: sqlite3.Connection | None = None) -> dict[str, Any] | None:
    query = """SELECT v.*,t.template_code,t.name AS template_name,t.report_type,t.process,t.status AS template_status,
        1 AS is_default FROM report_template_defaults d
        JOIN report_template_versions v ON v.template_version_id=d.template_version_id
        JOIN report_templates t ON t.template_id=v.template_id
        WHERE d.report_type=? AND d.process=? AND v.status='published' AND t.status='active'"""
    if connection is not None:
        return _version_dict(connection.execute(query, (REPORT_TYPE, process)).fetchone())
    with database.read_connection() as db:
        return _version_dict(db.execute(query, (REPORT_TYPE, process)).fetchone())


def list_templates(*, process: str = "", status: str = "", keyword: str = "", page: int = 1, page_size: int = 20) -> dict[str, Any]:
    clauses = ["1=1"]
    values: list[Any] = []
    if process:
        clauses.append("t.process=?"); values.append(process)
    if status:
        clauses.append("t.status=?"); values.append(status)
    if keyword:
        clauses.append("(t.name LIKE ? OR t.template_code LIKE ?)"); values.extend([f"%{keyword}%"] * 2)
    where = " AND ".join(clauses)
    with database.read_connection() as db:
        total = int(db.execute(f"SELECT COUNT(*) FROM report_templates t WHERE {where}", values).fetchone()[0])
        rows = db.execute(
            f"""SELECT t.*,
            (SELECT v.version_no FROM report_template_versions v WHERE v.template_id=t.template_id AND v.status='published' ORDER BY v.version_no DESC LIMIT 1) AS current_version,
            (SELECT v.template_version_id FROM report_template_versions v WHERE v.template_id=t.template_id AND v.status='draft' LIMIT 1) AS draft_version_id,
            CASE WHEN EXISTS(SELECT 1 FROM report_template_defaults d JOIN report_template_versions v ON v.template_version_id=d.template_version_id WHERE v.template_id=t.template_id) THEN 1 ELSE 0 END AS is_default
            FROM report_templates t WHERE {where} ORDER BY t.updated_at DESC LIMIT ? OFFSET ?""",
            [*values, page_size, (page - 1) * page_size],
        ).fetchall()
    return {"items": [{**dict(row), "is_default": bool(row["is_default"])} for row in rows], "total": total, "page": page, "page_size": page_size}


def get_template(template_id: str) -> dict[str, Any] | None:
    with database.read_connection() as db:
        template = db.execute("SELECT * FROM report_templates WHERE template_id=?", (template_id,)).fetchone()
        versions = db.execute(
            """SELECT v.*,CASE WHEN d.template_version_id=v.template_version_id THEN 1 ELSE 0 END AS is_default
            FROM report_template_versions v LEFT JOIN report_template_defaults d
            ON d.template_version_id=v.template_version_id WHERE v.template_id=?
            ORDER BY CASE WHEN v.status='draft' THEN 0 ELSE 1 END,v.version_no DESC,v.created_at DESC""",
            (template_id,),
        ).fetchall()
    if not template:
        return None
    item = dict(template)
    item["versions"] = [_version_dict(row) for row in versions]
    item["is_default"] = any(version["is_default"] for version in item["versions"])
    return item


def create_template(payload: dict[str, Any], reviewer: str) -> dict[str, Any]:
    process = str(payload.get("process") or "")
    if process not in SUPPORTED_PROCESSES:
        raise ValueError("不支持的登记流程")
    name = str(payload.get("name") or "").strip()
    code = str(payload.get("template_code") or "").strip()
    if not name or not code:
        raise ValueError("模板编码和名称不能为空")
    definition = deepcopy(payload.get("definition") or default_template_definition(process))
    definition["name"] = name
    validation = validate_template(definition, process)
    if not validation["valid"]:
        raise ValueError("模板结构不合法：" + validation["errors"][0]["message"])
    now = time.time(); template_id = uuid.uuid4().hex; version_id = uuid.uuid4().hex
    try:
        with database.write_connection(immediate=True) as db:
            db.execute("""INSERT INTO report_templates VALUES(?,?,?,?,?,'active',?,?,?,NULL)""",
                       (template_id, code, name, REPORT_TYPE, process, reviewer, now, now))
            db.execute("""INSERT INTO report_template_versions(
                template_version_id,template_id,version_no,status,schema_version,definition_json,
                lock_version,created_by,created_at) VALUES(?,?,NULL,'draft',?,?,1,?,?)""",
                (version_id, template_id, TEMPLATE_SCHEMA_VERSION, _canonical_json(definition), reviewer, now))
    except sqlite3.IntegrityError as error:
        raise RuntimeError("模板编码已存在") from error
    return get_template(template_id) or {}


def update_template(template_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    allowed = {key: str(changes[key]).strip() for key in ("name", "template_code") if key in changes}
    if not allowed or any(not value for value in allowed.values()):
        raise ValueError("模板名称或编码不能为空")
    assignments = ",".join(f"{key}=?" for key in allowed)
    try:
        with database.write_connection(immediate=True) as db:
            cursor = db.execute(f"UPDATE report_templates SET {assignments},updated_at=? WHERE template_id=? AND status='active'", [*allowed.values(), time.time(), template_id])
            if cursor.rowcount != 1:
                raise KeyError("模板不存在或已归档")
    except sqlite3.IntegrityError as error:
        raise RuntimeError("模板编码已存在") from error
    return get_template(template_id) or {}


def create_draft(template_id: str, source_version_id: str, reviewer: str) -> dict[str, Any]:
    now = time.time()
    with database.write_connection(immediate=True) as db:
        template = db.execute("SELECT * FROM report_templates WHERE template_id=? AND status='active'", (template_id,)).fetchone()
        if not template:
            raise KeyError("模板不存在或已归档")
        if db.execute("SELECT 1 FROM report_template_versions WHERE template_id=? AND status='draft'", (template_id,)).fetchone():
            raise RuntimeError("该模板已有可编辑草稿")
        source = db.execute("SELECT * FROM report_template_versions WHERE template_id=? AND template_version_id=?", (template_id, source_version_id)).fetchone()
        if not source:
            raise KeyError("源模板版本不存在")
        version_id = uuid.uuid4().hex
        db.execute("""INSERT INTO report_template_versions(
            template_version_id,template_id,version_no,status,schema_version,definition_json,
            lock_version,created_by,created_at) VALUES(?,?,NULL,'draft',?,?,1,?,?)""",
            (version_id, template_id, source["schema_version"], source["definition_json"], reviewer, now))
        db.execute("UPDATE report_templates SET updated_at=? WHERE template_id=?", (now, template_id))
    return get_template_version(version_id) or {}


def save_draft(template_id: str, version_id: str, definition: dict[str, Any], expected_version: int) -> dict[str, Any]:
    with database.write_connection(immediate=True) as db:
        template = db.execute("SELECT process FROM report_templates WHERE template_id=?", (template_id,)).fetchone()
        if not template:
            raise KeyError("模板不存在")
        validation = validate_template(definition, template["process"])
        if not validation["valid"]:
            raise ValueError("模板结构不合法：" + validation["errors"][0]["message"])
        cursor = db.execute("""UPDATE report_template_versions SET definition_json=?,lock_version=lock_version+1
            WHERE template_id=? AND template_version_id=? AND status='draft' AND lock_version=?""",
            (_canonical_json(definition), template_id, version_id, expected_version))
        if cursor.rowcount != 1:
            exists = db.execute("SELECT status FROM report_template_versions WHERE template_id=? AND template_version_id=?", (template_id, version_id)).fetchone()
            if not exists:
                raise KeyError("模板版本不存在")
            if exists["status"] != "draft":
                raise RuntimeError("已发布版本不可修改")
            raise RuntimeError("模板已被其他人修改，请刷新后重试")
        db.execute("UPDATE report_templates SET updated_at=? WHERE template_id=?", (time.time(), template_id))
    return get_template_version(version_id) or {}


def delete_draft(template_id: str, version_id: str) -> bool:
    with database.write_connection(immediate=True) as db:
        row = db.execute("SELECT status FROM report_template_versions WHERE template_id=? AND template_version_id=?", (template_id, version_id)).fetchone()
        if not row:
            return False
        if row["status"] != "draft":
            raise RuntimeError("已发布版本不可删除")
        db.execute("DELETE FROM report_template_versions WHERE template_version_id=?", (version_id,))
        db.execute("UPDATE report_templates SET updated_at=? WHERE template_id=?", (time.time(), template_id))
    return True


def publish_template(template_id: str, version_id: str, reviewer: str) -> dict[str, Any]:
    now = time.time()
    with database.write_connection(immediate=True) as db:
        row = db.execute("""SELECT v.*,t.process,t.report_type,t.status AS template_status
            FROM report_template_versions v JOIN report_templates t ON t.template_id=v.template_id
            WHERE v.template_id=? AND v.template_version_id=?""", (template_id, version_id)).fetchone()
        if not row:
            raise KeyError("模板版本不存在")
        if row["template_status"] != "active" or row["status"] != "draft":
            raise RuntimeError("只能发布启用模板的草稿版本")
        definition = json.loads(row["definition_json"] or "{}")
        validation = validate_template(definition, row["process"], row["report_type"])
        if not validation["valid"]:
            raise ValueError("模板校验失败：" + "；".join(item["message"] for item in validation["errors"][:5]))
        next_no = int(db.execute("SELECT COALESCE(MAX(version_no),0)+1 FROM report_template_versions WHERE template_id=?", (template_id,)).fetchone()[0])
        db.execute("UPDATE report_template_versions SET status='superseded',superseded_at=? WHERE template_id=? AND status='published'", (now, template_id))
        db.execute("""UPDATE report_template_versions SET version_no=?,status='published',published_at=?
            WHERE template_version_id=?""", (next_no, now, version_id))
        db.execute("""INSERT INTO report_template_defaults VALUES(?,?,?,?,?)
            ON CONFLICT(report_type,process) DO UPDATE SET template_version_id=excluded.template_version_id,
            updated_by=excluded.updated_by,updated_at=excluded.updated_at""",
            (row["report_type"], row["process"], version_id, reviewer, now))
        db.execute("UPDATE report_templates SET updated_at=? WHERE template_id=?", (now, template_id))
    return get_template_version(version_id) or {}


def archive_template(template_id: str) -> dict[str, Any]:
    with database.write_connection(immediate=True) as db:
        if db.execute("""SELECT 1 FROM report_template_defaults d JOIN report_template_versions v
            ON v.template_version_id=d.template_version_id WHERE v.template_id=?""", (template_id,)).fetchone():
            raise RuntimeError("默认模板不能归档，请先发布同流程的另一个模板")
        cursor = db.execute("UPDATE report_templates SET status='archived',archived_at=?,updated_at=? WHERE template_id=? AND status='active'", (time.time(), time.time(), template_id))
        if cursor.rowcount != 1:
            raise KeyError("模板不存在或已归档")
    return get_template(template_id) or {}
