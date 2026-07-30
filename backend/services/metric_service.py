from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from .metric_registry import METRIC_BY_CODE, list_metric_definitions
from ..storage import database


LOCAL_TIMEZONE = ZoneInfo("Asia/Shanghai")
MAX_PERIOD_DAYS = 366
OVERVIEW_TREND_CODES = {
    code for code in METRIC_BY_CODE if code.startswith(("case.", "review."))
}


@dataclass(frozen=True)
class MetricFilters:
    date_from: date
    date_to: date
    process: str = ""
    institution_name: str = ""
    reviewer: str = ""

    @property
    def start_ts(self) -> float:
        return datetime.combine(self.date_from, datetime.min.time(), LOCAL_TIMEZONE).timestamp()

    @property
    def end_ts(self) -> float:
        return datetime.combine(
            self.date_to + timedelta(days=1), datetime.min.time(), LOCAL_TIMEZONE
        ).timestamp()

    def public(self) -> dict[str, str]:
        return {
            "date_from": self.date_from.isoformat(),
            "date_to": self.date_to.isoformat(),
            "process": self.process,
            "institution_name": self.institution_name,
            "reviewer": self.reviewer,
        }


def metric_filters(
    date_from: str = "",
    date_to: str = "",
    process: str = "",
    institution_name: str = "",
    reviewer: str = "",
) -> MetricFilters:
    today = datetime.now(LOCAL_TIMEZONE).date()
    try:
        end = date.fromisoformat(date_to) if date_to else today
        start = date.fromisoformat(date_from) if date_from else end - timedelta(days=29)
    except ValueError as error:
        raise ValueError("日期必须使用 YYYY-MM-DD 格式") from error
    if end < start:
        raise ValueError("结束日期不得早于开始日期")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise ValueError(f"日期范围不得超过{MAX_PERIOD_DAYS}天")
    return MetricFilters(start, end, process.strip(), institution_name.strip(), reviewer.strip())


def _scope_where(filters: MetricFilters, date_field: str) -> tuple[str, list[Any]]:
    clauses = [f"{date_field}>=?", f"{date_field}<?"]
    values: list[Any] = [filters.start_ts, filters.end_ts]
    if filters.process:
        clauses.append("c.process=?")
        values.append(filters.process)
    if filters.institution_name:
        clauses.append("c.institution_name=?")
        values.append(filters.institution_name)
    if filters.reviewer:
        clauses.append("c.reviewer=?")
        values.append(filters.reviewer)
    return " AND ".join(clauses), values


def _average(values: Iterable[float]) -> float | None:
    clean = [value for value in values if value >= 0 and math.isfinite(value)]
    return round(sum(clean) / len(clean), 3) if clean else None


def _ratio(numerator: int | float, denominator: int | float) -> float | None:
    return round(float(numerator) * 100 / float(denominator), 2) if denominator else None


def _metric(
    code: str,
    value: int | float | None,
    *,
    numerator: int | float | None = None,
    denominator: int | float | None = None,
    sample_count: int | None = None,
) -> dict[str, Any]:
    definition = METRIC_BY_CODE[code]
    return {
        "code": code,
        "name": definition.name,
        "value": value,
        "unit": definition.unit,
        "numerator": numerator,
        "denominator": denominator,
        "sample_count": sample_count,
        "definition_version": definition.version,
    }


def _load_overview_rows(connection, filters: MetricFilters) -> dict[str, list[dict[str, Any]]]:
    case_where, case_values = _scope_where(filters, "c.created_at")
    run_where, run_values = _scope_where(filters, "t.created_at")
    cases = connection.execute(
        f"""SELECT c.*,t.started_at AS task_started_at,t.finished_at AS task_finished_at
        FROM review_cases c LEFT JOIN tasks t ON t.task_id=c.latest_task_id
        WHERE {case_where}""",
        case_values,
    ).fetchall()
    tasks = connection.execute(
        f"""SELECT t.* FROM tasks t JOIN case_runs cr ON cr.task_id=t.task_id
        JOIN review_cases c ON c.case_id=cr.case_id WHERE {run_where}""",
        run_values,
    ).fetchall()
    issues = connection.execute(
        f"""SELECT i.task_id,i.issue_id,d.status AS disposition_status
        FROM issues i JOIN tasks t ON t.task_id=i.task_id
        JOIN case_runs cr ON cr.task_id=t.task_id
        JOIN review_cases c ON c.case_id=cr.case_id
        LEFT JOIN issue_dispositions d ON d.task_id=i.task_id AND d.issue_id=i.issue_id
        WHERE {run_where}""",
        run_values,
    ).fetchall()
    manual = connection.execute(
        f"""SELECT mi.manual_issue_id FROM manual_issues mi
        JOIN tasks t ON t.task_id=mi.task_id
        JOIN case_runs cr ON cr.task_id=t.task_id
        JOIN review_cases c ON c.case_id=cr.case_id WHERE {run_where}""",
        run_values,
    ).fetchall()
    results = connection.execute(
        f"""SELECT rr.status,rr.result_json FROM rule_results rr
        JOIN tasks t ON t.task_id=rr.task_id
        JOIN case_runs cr ON cr.task_id=t.task_id
        JOIN review_cases c ON c.case_id=cr.case_id WHERE {run_where}""",
        run_values,
    ).fetchall()
    return {
        "cases": [dict(row) for row in cases],
        "tasks": [dict(row) for row in tasks],
        "issues": [dict(row) for row in issues],
        "manual": [dict(row) for row in manual],
        "results": [dict(row) for row in results],
    }


def _overview_metrics(rows: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    now = time.time()
    cases = rows["cases"]
    tasks = rows["tasks"]
    issues = rows["issues"]
    results = rows["results"]
    completed = [item for item in cases if item["workflow_status"] == "completed"]
    readable = [
        item for item in cases
        if item["workflow_status"] in {"pending_review", "completed"}
    ]
    high_risk = [item for item in readable if item["overall_risk"] == "高风险"]
    pending = [item for item in cases if item["workflow_status"] == "pending_review"]
    abnormal = [item for item in cases if item["workflow_status"] == "execution_abnormal"]
    statuses = [item.get("disposition_status") for item in issues]
    adopted = statuses.count("adopted")
    ignored = statuses.count("ignored")
    false_positive = statuses.count("false_positive")
    disposed = adopted + ignored + false_positive
    manual_count = len(rows["manual"])
    incomplete = sum(item["status"] in {"undetermined", "error"} for item in results)
    ai_durations = [
        item["finished_at"] - item["started_at"]
        for item in tasks if item.get("started_at") is not None and item.get("finished_at") is not None
    ]
    human_durations = [
        item["closed_at"] - item["review_started_at"]
        for item in completed
        if item.get("review_started_at") is not None and item.get("closed_at") is not None
    ]
    total_durations = [
        item["closed_at"] - item["created_at"]
        for item in completed if item.get("closed_at") is not None
    ]
    pending_ages = [
        now - item["task_finished_at"]
        for item in pending if item.get("task_finished_at") is not None
    ]
    return [
        _metric("case.created_count", len(cases), sample_count=len(cases)),
        _metric("case.completed_count", len(completed), sample_count=len(cases)),
        _metric("case.completion_rate", _ratio(len(completed), len(cases)), numerator=len(completed), denominator=len(cases), sample_count=len(cases)),
        _metric("case.pending_review_count", len(pending), sample_count=len(cases)),
        _metric("case.execution_abnormal_count", len(abnormal), sample_count=len(cases)),
        _metric("case.high_risk_rate", _ratio(len(high_risk), len(readable)), numerator=len(high_risk), denominator=len(readable), sample_count=len(readable)),
        _metric("review.ai_issue_count", len(issues), sample_count=len(issues)),
        _metric("review.confirmed_issue_count", adopted + manual_count, sample_count=len(issues) + manual_count),
        _metric("review.adoption_rate", _ratio(adopted, disposed), numerator=adopted, denominator=disposed, sample_count=disposed),
        _metric("review.ignored_rate", _ratio(ignored, disposed), numerator=ignored, denominator=disposed, sample_count=disposed),
        _metric("review.false_positive_rate", _ratio(false_positive, disposed), numerator=false_positive, denominator=disposed, sample_count=disposed),
        _metric("review.manual_issue_count", manual_count, sample_count=manual_count),
        _metric("review.incomplete_rate", _ratio(incomplete, len(results)), numerator=incomplete, denominator=len(results), sample_count=len(results)),
        _metric("review.ai_duration_avg", _average(ai_durations), sample_count=len(ai_durations)),
        _metric("review.human_duration_avg", _average(human_durations), sample_count=len(human_durations)),
        _metric("review.total_duration_avg", _average(total_durations), sample_count=len(total_durations)),
        _metric("review.pending_age_avg", _average(pending_ages), sample_count=len(pending_ages)),
    ]


def overview(filters: MetricFilters) -> dict[str, Any]:
    with database.read_connection() as connection:
        metrics = _overview_metrics(_load_overview_rows(connection, filters))
    return _response(filters, metrics=metrics)


def _periods(filters: MetricFilters, granularity: str) -> list[tuple[date, date]]:
    if granularity not in {"day", "week", "month"}:
        raise ValueError("granularity仅支持day、week或month")
    periods = []
    cursor = filters.date_from
    while cursor <= filters.date_to:
        if granularity == "day":
            end = cursor
        elif granularity == "week":
            end = min(cursor + timedelta(days=6), filters.date_to)
        else:
            next_month = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
            end = min(next_month - timedelta(days=1), filters.date_to)
        periods.append((cursor, end))
        cursor = end + timedelta(days=1)
    return periods


def trends(filters: MetricFilters, metric_codes: list[str], granularity: str) -> dict[str, Any]:
    codes = metric_codes or [
        "case.created_count", "case.completed_count", "review.ai_issue_count",
        "review.confirmed_issue_count", "review.incomplete_rate",
    ]
    unknown = [code for code in codes if code not in OVERVIEW_TREND_CODES]
    if unknown:
        raise ValueError(f"暂不支持趋势指标：{', '.join(unknown)}")
    series = {code: [] for code in codes}
    with database.read_connection() as connection:
        for start, end in _periods(filters, granularity):
            scoped = replace(filters, date_from=start, date_to=end)
            values = {
                item["code"]: item
                for item in _overview_metrics(_load_overview_rows(connection, scoped))
            }
            for code in codes:
                item = values[code]
                series[code].append({
                    "period_start": start.isoformat(),
                    "period_end": end.isoformat(),
                    "value": item["value"],
                    "numerator": item["numerator"],
                    "denominator": item["denominator"],
                    "sample_count": item["sample_count"],
                })
    return _response(filters, granularity=granularity, series=[{
        "code": code, "name": METRIC_BY_CODE[code].name,
        "unit": METRIC_BY_CODE[code].unit, "points": points,
    } for code, points in series.items()])


def rule_metrics(
    filters: MetricFilters,
    *,
    execution_method: str = "",
    keyword: str = "",
    sort_by: str = "rule.execution_count",
    sort_order: str = "desc",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    allowed_sorts = {
        "rule.execution_count", "rule.hit_rate", "rule.adoption_rate",
        "rule.false_positive_rate", "rule.incomplete_rate", "rule.error_rate",
        "rule.duration_avg", "rule_id",
    }
    if sort_by not in allowed_sorts:
        raise ValueError("不支持的规则指标排序字段")
    if sort_order not in {"asc", "desc"}:
        raise ValueError("sort_order仅支持asc或desc")
    where, values = _scope_where(filters, "t.created_at")
    method_clause = " AND rr.execution_method=?" if execution_method else ""
    if execution_method:
        values.append(execution_method)
    with database.read_connection() as connection:
        result_rows = connection.execute(
            f"""SELECT rr.rule_id,rr.status,rr.execution_method,t.snapshot_id,
            CAST(json_extract(rr.result_json,'$.duration_seconds') AS REAL) AS duration_seconds
            FROM rule_results rr
            JOIN tasks t ON t.task_id=rr.task_id
            JOIN case_runs cr ON cr.task_id=t.task_id
            JOIN review_cases c ON c.case_id=cr.case_id
            WHERE {where}{method_clause}""", values,
        ).fetchall()
        issue_rows = connection.execute(
            f"""SELECT i.rule_id,d.status FROM issues i
            JOIN tasks t ON t.task_id=i.task_id
            JOIN case_runs cr ON cr.task_id=t.task_id
            JOIN review_cases c ON c.case_id=cr.case_id
            LEFT JOIN issue_dispositions d ON d.task_id=i.task_id AND d.issue_id=i.issue_id
            WHERE {where}""", values[:len(values) - (1 if execution_method else 0)],
        ).fetchall()
        snapshot_ids = sorted({row["snapshot_id"] for row in result_rows})
        snapshot_rows = connection.execute(
            f"SELECT rules_json FROM snapshots WHERE snapshot_id IN ({','.join('?' for _ in snapshot_ids)})",
            snapshot_ids,
        ).fetchall() if snapshot_ids else []
    names: dict[str, str] = {}
    for snapshot in snapshot_rows:
        for rule in json.loads(snapshot["rules_json"] or "[]"):
            names[str(rule.get("rule_id") or "")] = str(rule.get("rule_name") or "")
    grouped: dict[str, dict[str, Any]] = {}
    for row in result_rows:
        item = grouped.setdefault(row["rule_id"], {
            "rule_id": row["rule_id"], "rule_name": "", "execution_methods": set(),
            "statuses": [], "durations": [], "dispositions": [],
        })
        item["execution_methods"].add(row["execution_method"])
        item["statuses"].append(row["status"])
        item["durations"].append(float(row["duration_seconds"] or 0))
    for row in issue_rows:
        if row["rule_id"] in grouped and row["status"]:
            grouped[row["rule_id"]]["dispositions"].append(row["status"])
    items = []
    needle = keyword.strip().lower()
    for item in grouped.values():
        item["rule_name"] = names.get(item["rule_id"], "")
        if needle and needle not in item["rule_id"].lower() and needle not in item["rule_name"].lower():
            continue
        statuses = item.pop("statuses")
        durations = item.pop("durations")
        dispositions = item.pop("dispositions")
        conclusive = statuses.count("passed") + statuses.count("failed")
        disposed = len(dispositions)
        metrics = {
            "rule.execution_count": len(statuses),
            "rule.hit_rate": _ratio(statuses.count("failed"), conclusive),
            "rule.adoption_rate": _ratio(dispositions.count("adopted"), disposed),
            "rule.false_positive_rate": _ratio(dispositions.count("false_positive"), disposed),
            "rule.incomplete_rate": _ratio(statuses.count("undetermined") + statuses.count("error"), len(statuses)),
            "rule.error_rate": _ratio(statuses.count("error"), len(statuses)),
            "rule.duration_avg": _average(durations),
        }
        items.append({
            **item,
            "execution_methods": sorted(item["execution_methods"]),
            "metrics": metrics,
            "samples": {
                "executions": len(statuses), "conclusive": conclusive,
                "disposed_issues": disposed,
            },
        })
    reverse = sort_order == "desc"
    if sort_by == "rule_id":
        items.sort(key=lambda item: item["rule_id"], reverse=reverse)
    else:
        populated = [item for item in items if item["metrics"].get(sort_by) is not None]
        empty = [item for item in items if item["metrics"].get(sort_by) is None]
        populated.sort(key=lambda item: item["metrics"][sort_by], reverse=reverse)
        items = populated + empty
    total = len(items)
    start = (page - 1) * page_size
    return _response(
        filters, items=items[start:start + page_size], total=total,
        page=page, page_size=page_size, sort_by=sort_by, sort_order=sort_order,
    )


def report_metrics(filters: MetricFilters) -> dict[str, Any]:
    job_where, job_values = _scope_where(filters, "j.created_at")
    access_where, access_values = _scope_where(filters, "l.created_at")
    with database.read_connection() as connection:
        jobs = [dict(row) for row in connection.execute(
            f"""SELECT j.*,rv.status AS version_status,rv.generation_method
            FROM report_generation_jobs j
            JOIN report_versions rv ON rv.report_version_id=j.report_version_id
            JOIN reports r ON r.report_id=rv.report_id
            JOIN review_cases c ON c.case_id=r.case_id WHERE {job_where}""",
            job_values,
        ).fetchall()]
        accesses = [dict(row) for row in connection.execute(
            f"""SELECT l.action,l.created_at FROM report_access_logs l
            JOIN reports r ON r.report_id=l.report_id
            JOIN review_cases c ON c.case_id=r.case_id WHERE {access_where}""",
            access_values,
        ).fetchall()]
    terminal = [item for item in jobs if item["status"] in {"succeeded", "failed"}]
    succeeded = [item for item in terminal if item["status"] == "succeeded"]
    published = [item for item in jobs if item["version_status"] in {"published", "superseded"}]
    fallback = [item for item in succeeded if item["generation_method"] == "deterministic_fallback"]
    retried = [item for item in jobs if int(item["attempt_count"] or 0) > 1]
    durations = [
        item["finished_at"] - item["started_at"] for item in terminal
        if item.get("started_at") is not None and item.get("finished_at") is not None
    ]
    previews = sum(item["action"] == "html_preview" for item in accesses)
    downloads = sum(item["action"] == "pdf_download" for item in accesses)
    metrics = [
        _metric("report.generated_count", len(jobs), sample_count=len(jobs)),
        _metric("report.published_count", len(published), sample_count=len(jobs)),
        _metric("report.generation_success_rate", _ratio(len(succeeded), len(terminal)), numerator=len(succeeded), denominator=len(terminal), sample_count=len(terminal)),
        _metric("report.fallback_rate", _ratio(len(fallback), len(succeeded)), numerator=len(fallback), denominator=len(succeeded), sample_count=len(succeeded)),
        _metric("report.retry_rate", _ratio(len(retried), len(jobs)), numerator=len(retried), denominator=len(jobs), sample_count=len(jobs)),
        _metric("report.duration_avg", _average(durations), sample_count=len(durations)),
        _metric("report.input_tokens", sum(int(item["input_tokens"] or 0) for item in jobs), sample_count=len(jobs)),
        _metric("report.output_tokens", sum(int(item["output_tokens"] or 0) for item in jobs), sample_count=len(jobs)),
        _metric("report.preview_count", previews, sample_count=len(accesses)),
        _metric("report.download_count", downloads, sample_count=len(accesses)),
    ]
    daily: dict[str, dict[str, int]] = {}
    for item in jobs:
        key = datetime.fromtimestamp(item["created_at"], LOCAL_TIMEZONE).date().isoformat()
        point = daily.setdefault(key, {"generated": 0, "succeeded": 0, "fallback": 0, "preview": 0, "download": 0})
        point["generated"] += 1
        point["succeeded"] += item["status"] == "succeeded"
        point["fallback"] += item["generation_method"] == "deterministic_fallback"
    for item in accesses:
        key = datetime.fromtimestamp(item["created_at"], LOCAL_TIMEZONE).date().isoformat()
        point = daily.setdefault(key, {"generated": 0, "succeeded": 0, "fallback": 0, "preview": 0, "download": 0})
        point["preview"] += item["action"] == "html_preview"
        point["download"] += item["action"] == "pdf_download"
    return _response(filters, metrics=metrics, trend=[{"date": key, **daily[key]} for key in sorted(daily)])


def filter_options() -> dict[str, Any]:
    with database.read_connection() as connection:
        institutions = [row[0] for row in connection.execute(
            "SELECT DISTINCT institution_name FROM review_cases WHERE institution_name<>'' ORDER BY institution_name"
        ).fetchall()]
        reviewers = [row[0] for row in connection.execute(
            "SELECT DISTINCT reviewer FROM review_cases WHERE reviewer<>'' ORDER BY reviewer"
        ).fetchall()]
        rule_ids = [row[0] for row in connection.execute(
            "SELECT DISTINCT rule_id FROM rule_results ORDER BY rule_id"
        ).fetchall()]
    return {
        "generated_at": time.time(),
        "processes": ["pre_registration", "pre_report", "initial", "termination"],
        "institutions": institutions,
        "reviewers": reviewers,
        "rule_ids": rule_ids,
    }


def definitions(topic: str = "", keyword: str = "") -> dict[str, Any]:
    items = list_metric_definitions(topic, keyword)
    return {"generated_at": time.time(), "items": items, "total": len(items)}


def _response(filters: MetricFilters, **payload: Any) -> dict[str, Any]:
    return {
        "period": {"date_from": filters.date_from.isoformat(), "date_to": filters.date_to.isoformat(), "timezone": "Asia/Shanghai"},
        "filters": filters.public(),
        "generated_at": time.time(),
        **payload,
    }
