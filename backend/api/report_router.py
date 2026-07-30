from __future__ import annotations

import html
import re
from typing import Any, Optional
from urllib.parse import quote, unquote

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from ..services.case_service import build_report, render_report_pdf
from ..services.report_engine import REPORT_MANAGER
from ..services.report_template_renderer import render_document_html, render_document_pdf
from ..services.report_prompts import (
    build_executive_summary_prefix,
    review_outcome_from_snapshot,
)
from ..storage import database


router = APIRouter(prefix="/api/rule-engine/reports", tags=["report-center"])


class GenerateInput(BaseModel):
    case_id: str
    task_id: Optional[str] = None
    template_version_id: Optional[str] = None


class VoidInput(BaseModel):
    reason: str = Field(min_length=1)


def _reviewer(value: Optional[str]) -> str:
    reviewer = unquote(value or "").strip()
    if not reviewer:
        raise HTTPException(status_code=400, detail="请提供 X-Reviewer-Name 审查员姓名")
    return reviewer


def _report_or_404(report_id: str) -> dict[str, Any]:
    report = database.get_logical_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    return report


def _version_or_404(report_id: str, version_id: str) -> dict[str, Any]:
    version = database.get_report_version(report_id, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="报告版本不存在")
    return version


@router.get("")
def list_reports(
    keyword: str = "",
    process: str = "",
    status: str = "",
    template_id: str = "",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    return database.list_report_center(
        keyword=keyword, process=process, status=status, template_id=template_id,
        page=page, page_size=page_size
    )


@router.post("/generate")
async def generate_report(
    payload: GenerateInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name)
    case = database.get_case(payload.case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="案件不存在")
    task_id = payload.task_id or case["latest_task_id"]
    try:
        snapshot = build_report(payload.case_id, task_id)
        created = database.create_draft_report_job(
            payload.case_id, task_id, snapshot, reviewer,
            template_version_id=payload.template_version_id,
        )
    except (KeyError, ValueError, RuntimeError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    REPORT_MANAGER.start(created["job_id"])
    return created


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    job = database.get_report_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="生成任务不存在")
    return job


@router.get("/{report_id}")
def get_report(report_id: str):
    return _report_or_404(report_id)


@router.get("/{report_id}/versions/{version_id}")
def get_version(report_id: str, version_id: str):
    return _version_or_404(report_id, version_id)


@router.post("/{report_id}/versions/{version_id}/regenerate")
async def regenerate_version(
    report_id: str,
    version_id: str,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name)
    report = _report_or_404(report_id)
    version = _version_or_404(report_id, version_id)
    created = database.create_draft_report_job(
        report["case_id"],
        version["task_id"],
        version["deterministic_report"],
        reviewer,
        trigger_type="regeneration",
        snapshot_id=version["snapshot_id"],
        template_version_id=version.get("template_version_id"),
    )
    REPORT_MANAGER.start(created["job_id"])
    return created


@router.post("/{report_id}/versions/{version_id}/publish")
def publish_version(
    report_id: str,
    version_id: str,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name)
    try:
        return database.publish_report_version(report_id, version_id, reviewer)
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/{report_id}/versions/{version_id}/void")
def void_version(
    report_id: str,
    version_id: str,
    payload: VoidInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name)
    try:
        return database.void_report_version(report_id, version_id, reviewer, payload.reason)
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.delete("/{report_id}/versions/{version_id}")
def delete_version(
    report_id: str,
    version_id: str,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    _reviewer(reviewer_name)
    try:
        if not database.delete_draft_report_version(report_id, version_id):
            raise HTTPException(status_code=404, detail="报告版本不存在")
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"deleted": True, "report_version_id": version_id}


def _render_html(report: dict[str, Any]) -> str:
    case = report.get("case", {})
    analysis = report.get("ai_analysis", {})
    outcome = report.get("review_outcome") or review_outcome_from_snapshot(report)
    executive_summary = build_executive_summary_prefix(outcome)
    risk_overview = str(analysis.get("risk_overview") or "").strip()
    if risk_overview:
        executive_summary += f" {risk_overview}"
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

    def issue_items(items: list[dict[str, Any]]) -> str:
        labels = {
            "adopted": "已采纳", "ignored": "已忽略",
            "false_positive": "误报", "pending": "待处置",
        }
        output = []
        for item in items:
            disposition = item.get("disposition") or {}
            status = disposition.get("status") or "pending"
            if item.get("source") == "manual":
                status_label = "人工新增"
            else:
                status_label = labels.get(status, status)
            issue_id = item.get("issue_id") or item.get("manual_issue_id") or ""
            summary = item.get("issue_summary") or item.get("summary") or ""
            comment = disposition.get("comment") or ""
            comment_html = (
                f'<div class="issue-comment">处置意见：{html.escape(str(comment))}</div>'
                if comment else ""
            )
            formula = item.get("formula_comparison") or {}
            formula_html = ""
            if formula:
                operands = "".join(
                    f'<div>参与字段：{html.escape(str(operand.get("location") or "-"))} = '
                    f'{html.escape(str(operand.get("value") or ""))}</div>'
                    for operand in formula.get("operands") or []
                )
                expected = (
                    f'<div>原始填报值：{html.escape(str(formula.get("expected_field")))} = '
                    f'{html.escape(str(formula.get("expected_value") or ""))}</div>'
                    if formula.get("expected_field") else ""
                )
                difference = (
                    f'<div>差异：{html.escape(str(formula.get("difference")))}</div>'
                    if formula.get("difference") else ""
                )
                formula_html = (
                    f'<div class="formula-detail"><div>计算公式：{html.escape(str(formula.get("expression") or ""))}</div>'
                    f'{operands}{expected}<div>公式计算结果：{html.escape(str(formula.get("computed_value") or ""))}</div>{difference}</div>'
                )
            output.append(
                f'<li><div><span class="badge {html.escape(str(status))}">{html.escape(str(status_label))}</span>'
                f'<strong>{html.escape(str(item.get("risk_level") or ""))}</strong> '
                f'<span class="issue-id">{html.escape(str(issue_id))}</span></div>'
                f'<div>{html.escape(str(summary))}</div>{formula_html}{comment_html}</li>'
            )
        return "".join(output) or '<li class="empty">无</li>'

    incomplete = "".join(
        f'<li><strong>{html.escape(str(item.get("rule_id") or ""))}</strong>：'
        f'{html.escape(str(item.get("summary") or item.get("error") or "无法完整判断"))}</li>'
        for item in report.get("incomplete_results", [])
    ) or '<li class="empty">无</li>'
    risks = "".join(
        f"<li>{html.escape(str(item.get('title', '')))}：{html.escape(str(item.get('analysis', '')))}</li>"
        for item in analysis.get("key_risks", [])
    ) or '<li class="empty">无</li>'
    metrics = [
        ("AI提示", outcome["ai_detected_count"]),
        ("人工确认", outcome["confirmed_issue_count"]),
        ("忽略", outcome["ignored_count"]),
        ("误报", outcome["false_positive_count"]),
        ("未完整判断", outcome["incomplete_count"]),
    ]
    if outcome.get("manual_issue_count"):
        metrics.insert(2, ("人工新增", outcome["manual_issue_count"]))
    metric_html = "".join(
        f'<div class="metric"><strong>{value}</strong><span>{html.escape(label)}</span></div>'
        for label, value in metrics
    )
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <title>信托产品登记审核报告</title><style>
    body{{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;max-width:900px;margin:32px auto;color:#172033;line-height:1.7;padding:0 24px}}
    h1{{border-bottom:2px solid #4a54a8;padding-bottom:12px}} h2{{margin-top:28px}} table{{border-collapse:collapse;width:100%}}td{{border:1px solid #d9dce8;padding:8px}}.label{{width:140px;background:#f5f6fa;font-weight:600}}
    .metrics{{display:grid;grid-template-columns:repeat(auto-fit,minmax(105px,1fr));gap:1px;margin:24px 0;background:#d9dce8;border:1px solid #d9dce8}}.metric{{display:flex;flex-direction:column;align-items:center;padding:14px 8px;background:#fff}}.metric strong{{font-size:24px;color:#35419a}}.metric span{{font-size:13px;color:#667085}}
    .issue-list{{padding-left:24px}}.issue-list li{{padding:10px 0;border-bottom:1px solid #e5e7eb}}.issue-list .empty{{color:#667085}}.badge{{display:inline-block;margin-right:8px;padding:1px 7px;border-radius:3px;background:#e9edf7;color:#344054;font-size:12px}}.badge.adopted{{background:#dcfce7;color:#166534}}.badge.ignored{{background:#f2f4f7;color:#475467}}.badge.false_positive{{background:#fee2e2;color:#991b1b}}.issue-id{{margin-left:8px;color:#667085;font-size:12px}}.issue-comment{{margin-top:4px;color:#475467;font-size:13px}}.formula-detail{{margin-top:7px;padding:7px 9px;border-left:3px solid #4a54a8;background:#f7f8fc;font-size:13px;color:#344054}}
    </style></head><body><h1>信托产品登记审核报告</h1><table>
    <tr><td class="label">产品名称</td><td>{html.escape(str(case.get('product_name') or '-'))}</td></tr>
    <tr><td class="label">申报机构</td><td>{html.escape(str(case.get('institution_name') or '-'))}</td></tr>
    <tr><td class="label">总体结论</td><td>{html.escape(str(report.get('conclusion') or '-'))}</td></tr>
    <tr><td class="label">总体风险</td><td>{html.escape(str(report.get('overall_risk') or '-'))}</td></tr></table>
    <div class="metrics">{metric_html}</div>
    <h2>执行摘要</h2><p>{html.escape(executive_summary)}</p>
    <h2>关键风险分析</h2><ul>{risks}</ul>
    <h2>人工确认问题（{len(confirmed)}）</h2><ol class="issue-list">{issue_items(confirmed)}</ol>
    <h2>未采纳的AI提示（{len(excluded)}）</h2><ol class="issue-list">{issue_items(excluded)}</ol>
    {f'<h2>待人工处置的AI提示（{len(pending)}）</h2><ol class="issue-list">{issue_items(pending)}</ol>' if pending else ''}
    <h2>未完整判断事项（{outcome['incomplete_count']}）</h2><ol class="issue-list">{incomplete}</ol>
    </body></html>"""


@router.get("/{report_id}/versions/{version_id}/html", response_class=HTMLResponse)
def preview_html(report_id: str, version_id: str):
    version = _version_or_404(report_id, version_id)
    report = version["final_report"] or version["deterministic_report"]
    database.log_report_access(report_id, version_id, "html_preview")
    sections = report.get("rendered_sections")
    return HTMLResponse(render_document_html(sections) if sections else _render_html(report))


@router.get("/{report_id}/versions/{version_id}/pdf")
def download_pdf(report_id: str, version_id: str):
    logical = _report_or_404(report_id)
    version = _version_or_404(report_id, version_id)
    if version["status"] not in {"published", "superseded"}:
        raise HTTPException(status_code=409, detail="只有已发布的正式版本可以下载PDF")
    report = dict(version["final_report"])
    report.update({
        "report_id": version_id,
        "report_version": version["version_no"],
        "generated_by": version["created_by"],
        "generated_at": version["published_at"],
    })
    sections = report.get("rendered_sections")
    content = render_document_pdf(sections) if sections else render_report_pdf(report)
    process = {"pre_registration": "预登记", "pre_report": "事前报告", "initial": "初始登记", "termination": "终止登记"}.get(logical["process"], logical["process"])
    product = re.sub(r'[\x00-\x1f\\/:*?"<>|]+', "_", logical.get("product_name") or logical.get("product_code") or "产品")
    filename = f"{process}_{product}_审核报告_V{version['version_no']}.pdf"
    database.log_report_access(report_id, version_id, "pdf_download")
    return Response(content=content, media_type="application/pdf", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})
