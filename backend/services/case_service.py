from __future__ import annotations

from typing import Any

from ..services.review_engine import get_review_result
from ..services.report_prompts import build_executive_summary_prefix, review_outcome_from_snapshot
from ..storage import database


EDITABLE_TASK_STATUSES = {"done", "partial_failed"}
REPORT_SNAPSHOT_SCHEMA_VERSION = "CaseReportSnapshotV1"


def require_case_task(case_id: str, task_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    case = database.get_case(case_id)
    if case is None:
        raise KeyError("案件不存在")
    if not database.case_contains_task(case_id, task_id):
        raise KeyError("审核运行不属于该案件")
    task = database.get_task_row(task_id)
    if task is None:
        raise KeyError("审核任务不存在")
    return case, task


def ensure_run_editable(case_id: str, task_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    case, task = require_case_task(case_id, task_id)
    if case["latest_task_id"] != task_id:
        raise ValueError("历史审核运行只允许查看")
    if task["status"] not in EDITABLE_TASK_STATUSES:
        raise ValueError("规则审核尚未完整结束，暂不能人工处置")
    if database.has_final_report_snapshot(task_id):
        raise ValueError("该审核运行已完成并生成正式报告")
    return case, task


def build_report_snapshot(case_id: str, task_id: str) -> dict[str, Any]:
    case, task = require_case_task(case_id, task_id)
    result = get_review_result(task_id)
    if result is None:
        raise ValueError("审核结果不存在")
    dispositions = {
        item["issue_id"]: item for item in database.list_dispositions(task_id)
    }
    ai_issues = []
    for issue in result.issues:
        item = issue.model_dump(mode="json")
        item["source"] = "ai"
        item["disposition"] = dispositions.get(issue.issue_id)
        ai_issues.append(item)
    manual_issues = [
        {
            **item,
            "source": "manual",
            "disposition": {
                "status": "adopted",
                "comment": "人工新增并确认",
                "reviewer": item["creator"],
                "updated_at": item["updated_at"],
            },
        }
        for item in database.list_manual_issues(task_id)
    ]
    comments = database.get_comments(task_id)
    incomplete = [
        item.model_dump(mode="json")
        for item in result.rule_results
        if item.status in {"undetermined", "error"}
    ]
    confirmed_issues = [
        item for item in ai_issues if (item.get("disposition") or {}).get("status") == "adopted"
    ] + manual_issues
    pending_issues = [item for item in ai_issues if not item.get("disposition")]
    risks = {
        "高风险": sum(item["risk_level"] == "高风险" for item in confirmed_issues),
        "中风险": sum(item["risk_level"] == "中风险" for item in confirmed_issues),
        "低风险": sum(item["risk_level"] == "低风险" for item in confirmed_issues),
    }
    issue_count = len(ai_issues) + len(manual_issues)
    if pending_issues:
        conclusion = "AI发现审核问题，待人工处置"
        pending_risks = {item["risk_level"] for item in pending_issues}
        overall_risk = next(
            (risk for risk in ("高风险", "中风险", "低风险") if risk in pending_risks),
            "待审查",
        )
    elif risks["高风险"]:
        conclusion = "发现高风险审核问题，需重点核查"
        overall_risk = "高风险"
    elif risks["中风险"]:
        conclusion = "发现中风险审核问题，需核查处理"
        overall_risk = "中风险"
    elif confirmed_issues:
        conclusion = "发现低风险审核问题或优化建议"
        overall_risk = "低风险"
    else:
        conclusion = "未发现审核问题"
        overall_risk = "未发现问题"
    snapshot = database.get_snapshot(task["snapshot_id"])
    return {
        "snapshot_schema_version": REPORT_SNAPSHOT_SCHEMA_VERSION,
        "case": {
            key: case.get(key)
            for key in (
                "case_id", "process", "product_code", "product_name", "institution_code",
                "institution_name", "submission_no", "created_at",
            )
        },
        "run": {
            "task_id": task_id,
            "status": task["status"],
            "snapshot_id": task["snapshot_id"],
            "snapshot_sha256": snapshot.sha256 if snapshot else "",
            "review_mode": result.review_mode,
            "started_at": task["started_at"],
            "finished_at": task["finished_at"],
            "total_rules": result.summary.total_rules,
        },
        "conclusion": conclusion,
        "overall_risk": overall_risk,
        "statistics": {
            "issue_count": issue_count,
            "ai_issue_count": len(ai_issues),
            "manual_issue_count": len(manual_issues),
            "confirmed_issue_count": len(confirmed_issues),
            "ignored_issue_count": sum(
                (item.get("disposition") or {}).get("status") == "ignored" for item in ai_issues
            ),
            "false_positive_count": sum(
                (item.get("disposition") or {}).get("status") == "false_positive" for item in ai_issues
            ),
            "disposed_count": len(dispositions),
            "pending_disposition_count": len(pending_issues),
            "incomplete_count": len(incomplete),
            **risks,
        },
        "issues": ai_issues + manual_issues,
        "incomplete_results": incomplete,
        "comments": comments,
    }


def build_report(case_id: str, task_id: str) -> dict[str, Any]:
    """Backward-compatible name for the live deterministic snapshot builder."""
    return build_report_snapshot(case_id, task_id)


def render_report_pdf(report: dict[str, Any]) -> bytes:
    import fitz

    document = fitz.open()
    width, height = fitz.paper_size("a4")
    margin = 42
    bottom = 46
    font_name = "china-s"
    page = None
    cursor_y = 0.0
    page_number = 0

    def new_page():
        nonlocal page, cursor_y, page_number
        page = document.new_page(width=width, height=height)
        page.insert_font(fontname=font_name)
        page_number += 1
        cursor_y = margin
        page.insert_text((margin, cursor_y), "信托产品登记审核报告", fontname=font_name, fontsize=16)
        cursor_y += 24

    def wrapped(text: Any, limit: int = 48) -> list[str]:
        value = str(text or "-").replace("\r", "").strip() or "-"
        lines: list[str] = []
        for paragraph in value.split("\n"):
            if not paragraph:
                lines.append("")
                continue
            while len(paragraph) > limit:
                lines.append(paragraph[:limit])
                paragraph = paragraph[limit:]
            lines.append(paragraph)
        return lines

    def write(text: Any, size: float = 10, indent: float = 0, gap: float = 5):
        nonlocal cursor_y
        for line in wrapped(text, 46 if indent else 52):
            if page is None or cursor_y > height - bottom:
                new_page()
            page.insert_text((margin + indent, cursor_y), line, fontname=font_name, fontsize=size)
            cursor_y += size + gap

    new_page()
    process_labels = {
        "pre_registration": "预登记",
        "pre_report": "事前报告",
        "initial": "初始登记",
        "termination": "终止登记",
    }
    case = report["case"]
    run = report["run"]
    write(f"登记流程：{process_labels.get(case['process'], case['process'])}    报告版本：V{report.get('report_version', '-')}    任务：{run['task_id']}")
    write(f"产品编号：{case.get('product_code') or '-'}")
    write(f"产品名称：{case.get('product_name') or '-'}")
    write(f"申报机构：{case.get('institution_name') or '-'}")
    write(f"申请编号：{case.get('submission_no') or '-'}")
    write(f"审查结论：{report['conclusion']}（{report['overall_risk']}）", size=12)
    stats = report["statistics"]
    outcome = report.get("review_outcome") or review_outcome_from_snapshot(report)
    write("审核结果概览", size=13)
    write(
        f"AI提示 {outcome['ai_detected_count']} 项；人工确认 {outcome['confirmed_issue_count']} 项；"
        f"忽略 {outcome['ignored_count']} 项；误报 {outcome['false_positive_count']} 项；"
        f"未完整判断 {outcome['incomplete_count']} 项。"
    )
    if outcome["manual_issue_count"]:
        write(f"人工确认问题中包含人工新增 {outcome['manual_issue_count']} 项。", size=9)
    write(
        f"已确认问题风险分布：高风险 {stats['高风险']}，"
        f"中风险 {stats['中风险']}，低风险 {stats['低风险']}。",
        size=9,
    )
    analysis = report.get("ai_analysis") or {}
    executive_summary = build_executive_summary_prefix(outcome)
    risk_overview = str(analysis.get("risk_overview") or "").strip()
    if risk_overview:
        executive_summary += f" {risk_overview}"
    write("执行摘要", size=13)
    write(executive_summary, size=10)
    if analysis.get("key_risks"):
        write("关键风险分析", size=13)
        for item in analysis["key_risks"]:
            write(f"{item.get('title') or '风险事项'}：{item.get('analysis') or '-'}", size=9)
    all_issues = report.get("issues", [])
    confirmed = [
        item for item in all_issues
        if item.get("source") == "manual"
        or (item.get("disposition") or {}).get("status") == "adopted"
    ]
    excluded = [
        item for item in all_issues
        if (item.get("disposition") or {}).get("status") in {"ignored", "false_positive"}
    ]
    pending = [
        item for item in all_issues
        if item.get("source") == "ai" and not item.get("disposition")
    ]

    def write_issue_group(title: str, issues: list[dict[str, Any]]) -> None:
        write(f"{title}（{len(issues)}）", size=13)
        if not issues:
            write("无", size=9)
            return
        status_labels = {
            "adopted": "已采纳", "ignored": "已忽略",
            "false_positive": "误报", "pending": "待处置",
        }
        for index, issue in enumerate(issues, start=1):
            summary = issue.get("issue_summary") or issue.get("summary") or ""
            dimension = issue.get("review_dimension", "")
            disposition = issue.get("disposition") or {}
            status = disposition.get("status") or "pending"
            status_label = "人工新增" if issue.get("source") == "manual" else status_labels.get(status, status)
            write(
                f"{index}. [{status_label}] [{issue.get('risk_level', '')}] [{dimension}] {summary}",
                size=11,
            )
            evidence = issue.get("issue_location") or issue.get("evidence") or []
            for item in evidence:
                write(
                    f"证据：{item.get('material_name', '')} {item.get('location', '')} = {item.get('value', '')}",
                    size=9,
                    indent=12,
                )
            formula = issue.get("formula_comparison") or {}
            if formula:
                write(f"计算公式：{formula.get('expression', '-')}", size=9, indent=12)
                for operand in formula.get("operands") or []:
                    write(
                        f"参与字段：{operand.get('location', '')} = {operand.get('value', '')}",
                        size=9,
                        indent=12,
                    )
                if formula.get("expected_field"):
                    write(
                        f"原始填报值：{formula.get('expected_field')} = {formula.get('expected_value', '')}",
                        size=9,
                        indent=12,
                    )
                write(f"公式计算结果：{formula.get('computed_value', '')}", size=9, indent=12)
                if formula.get("difference"):
                    write(f"差异：{formula.get('difference')}", size=9, indent=12)
            basis = issue.get("rule_basis") or {}
            basis_text = issue.get("basis_text") or basis.get("rule_text") or basis.get("basis_file")
            if basis_text:
                write(f"依据：{basis_text}", size=9, indent=12)
            write(
                f"审查员：{disposition.get('reviewer', '-')}；处置意见：{disposition.get('comment') or '-'}",
                size=9,
                indent=12,
            )

    write_issue_group("人工确认问题", confirmed)
    write_issue_group("未采纳的AI提示", excluded)
    if pending:
        write_issue_group("待人工处置的AI提示", pending)
    if report["incomplete_results"]:
        write("未完整判断", size=13)
        for item in report["incomplete_results"]:
            write(f"{item['rule_id']}：{item.get('summary') or item.get('error') or '无法完整判断'}", size=9)
        write(f"人工确认说明：{report['comments'].get('incomplete_acknowledgement') or '-'}", size=9)
    write("审查意见", size=13)
    write(f"标准化意见：{report['comments'].get('standard_comment') or '-'}", size=9)
    write(f"自主意见：{report['comments'].get('custom_comment') or '-'}", size=9)
    if analysis.get("remediation_suggestions"):
        write("整改建议", size=13)
        for item in analysis["remediation_suggestions"]:
            write(f"[{item.get('priority', 'medium')}] {item.get('suggestion') or '-'}", size=9)
    write(f"审查员：{report.get('generated_by', '-')}    生成时间：{report.get('generated_at', '-')}", size=9)
    for number, report_page in enumerate(document, start=1):
        report_page.insert_text(
            (width / 2 - 12, height - 24), f"第 {number} 页", fontname=font_name, fontsize=8
        )
    content = document.tobytes(garbage=4, deflate=True)
    document.close()
    return content
