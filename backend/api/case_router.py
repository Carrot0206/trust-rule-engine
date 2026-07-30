from __future__ import annotations

import re
from typing import Any, Literal, Optional
from urllib.parse import quote, unquote

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..services.ai_client import load_ai_config
from ..services.case_service import build_report, ensure_run_editable, render_report_pdf, require_case_task
from ..services.report_engine import REPORT_MANAGER
from ..services.report_template_renderer import render_document_pdf
from ..services.review_engine import get_review_result
from ..storage import database


router = APIRouter(prefix="/api/rule-engine/cases", tags=["review-cases"])


class CasePatch(BaseModel):
    product_code: Optional[str] = None
    product_name: Optional[str] = None
    institution_code: Optional[str] = None
    institution_name: Optional[str] = None
    submission_no: Optional[str] = None


class DispositionInput(BaseModel):
    status: Literal["adopted", "ignored", "false_positive"]
    comment: str = ""
    expected_version: int = Field(ge=0)


class EvidenceInput(BaseModel):
    material_name: str = ""
    location: str = ""
    value: str = ""


class ManualIssueInput(BaseModel):
    risk_level: Literal["高风险", "中风险", "低风险"]
    review_dimension: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    evidence: list[EvidenceInput] = Field(default_factory=list)
    basis_text: str = ""
    suggestion: str = ""


class CommentInput(BaseModel):
    standard_comment: str = ""
    custom_comment: str = ""
    incomplete_acknowledgement: str = ""


class BatchDeleteCasesInput(BaseModel):
    case_ids: list[str] = Field(min_length=1)


def _reviewer(value: Optional[str]) -> str:
    reviewer = unquote(value or "").strip()
    if not reviewer:
        raise HTTPException(status_code=400, detail="请提供 X-Reviewer-Name 审查员姓名")
    return reviewer


def _case_or_404(case_id: str) -> dict[str, Any]:
    case = database.get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="案件不存在")
    return case


def _validate_run(case_id: str, task_id: str, editable: bool = False):
    try:
        return ensure_run_editable(case_id, task_id) if editable else require_case_task(case_id, task_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error.args[0])) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("")
def get_cases(
    process: str = "",
    execution_status: str = "",
    workflow_status: str = "",
    risk: str = "",
    reviewer: str = "",
    keyword: str = "",
    created_from: Optional[float] = None,
    created_to: Optional[float] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    return database.list_cases(
        process=process,
        execution_status=execution_status,
        workflow_status=workflow_status,
        risk=risk,
        reviewer=reviewer,
        keyword=keyword,
        created_from=created_from,
        created_to=created_to,
        page=page,
        page_size=page_size,
    )


@router.post("/batch-delete")
def batch_delete_cases(
    payload: BatchDeleteCasesInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    _reviewer(reviewer_name)
    try:
        return database.delete_cases(payload.case_ids)
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/{case_id}")
def get_case_detail(case_id: str):
    case = _case_or_404(case_id)
    case["runs"] = database.list_case_runs(case_id)
    case["reports"] = database.list_reports(case_id)
    case["report_state"] = database.get_case_report_state(case_id)
    case["latest_materials"] = database.get_task_materials(case["latest_task_id"])
    return case


@router.patch("/{case_id}")
def patch_case(
    case_id: str,
    payload: CasePatch,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    _reviewer(reviewer_name)
    updated = database.update_case_metadata(case_id, payload.model_dump(exclude_unset=True))
    if updated is None:
        raise HTTPException(status_code=404, detail="案件不存在")
    return updated


@router.delete("/{case_id}")
def delete_case(
    case_id: str,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    _reviewer(reviewer_name)
    if database.get_case(case_id) is None:
        raise HTTPException(status_code=404, detail="案件不存在")
    try:
        return database.delete_cases([case_id])
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/{case_id}/runs")
def get_runs(case_id: str):
    _case_or_404(case_id)
    return database.list_case_runs(case_id)


@router.get("/{case_id}/runs/{task_id}/dispositions")
def get_dispositions(case_id: str, task_id: str):
    _validate_run(case_id, task_id)
    return {
        "dispositions": database.list_dispositions(task_id),
        "manual_issues": database.list_manual_issues(task_id),
        "comments": database.get_comments(task_id),
    }


@router.put("/{case_id}/runs/{task_id}/issues/{issue_id}/disposition")
def put_disposition(
    case_id: str,
    task_id: str,
    issue_id: str,
    payload: DispositionInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name)
    _validate_run(case_id, task_id, editable=True)
    result = get_review_result(task_id)
    if result is None or issue_id not in {issue.issue_id for issue in result.issues}:
        raise HTTPException(status_code=404, detail="审核问题不存在")
    comment = payload.comment.strip()
    try:
        return database.save_disposition(
            task_id, issue_id, payload.status, comment, reviewer, payload.expected_version
        )
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/{case_id}/runs/{task_id}/activity")
def get_activity(case_id: str, task_id: str):
    _validate_run(case_id, task_id)
    return database.list_activity(task_id)


@router.post("/{case_id}/runs/{task_id}/manual-issues")
def post_manual_issue(
    case_id: str,
    task_id: str,
    payload: ManualIssueInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name)
    _validate_run(case_id, task_id, editable=True)
    return database.create_manual_issue(task_id, payload.model_dump(mode="json"), reviewer)


@router.put("/{case_id}/runs/{task_id}/manual-issues/{manual_issue_id}")
def put_manual_issue(
    case_id: str,
    task_id: str,
    manual_issue_id: str,
    payload: ManualIssueInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name)
    _validate_run(case_id, task_id, editable=True)
    updated = database.update_manual_issue(
        task_id, manual_issue_id, payload.model_dump(mode="json"), reviewer
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="人工问题不存在")
    return updated


@router.delete("/{case_id}/runs/{task_id}/manual-issues/{manual_issue_id}")
def remove_manual_issue(
    case_id: str,
    task_id: str,
    manual_issue_id: str,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    _reviewer(reviewer_name)
    _validate_run(case_id, task_id, editable=True)
    if not database.delete_manual_issue(task_id, manual_issue_id):
        raise HTTPException(status_code=404, detail="人工问题不存在")
    return {"deleted": True, "manual_issue_id": manual_issue_id}


@router.put("/{case_id}/runs/{task_id}/comments")
def put_comments(
    case_id: str,
    task_id: str,
    payload: CommentInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name)
    _validate_run(case_id, task_id, editable=True)
    return database.save_comments(task_id, payload.model_dump(), reviewer)


@router.get("/{case_id}/runs/{task_id}/report/preview")
def preview_report(case_id: str, task_id: str):
    _validate_run(case_id, task_id)
    try:
        return build_report(case_id, task_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/{case_id}/runs/{task_id}/complete")
async def complete_review(
    case_id: str,
    task_id: str,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name)
    _validate_run(case_id, task_id, editable=True)
    result = get_review_result(task_id)
    if result is None:
        raise HTTPException(status_code=409, detail="审核结果不存在")
    dispositions = database.list_dispositions(task_id)
    pending = {issue.issue_id for issue in result.issues} - {
        item["issue_id"] for item in dispositions
    }
    if pending:
        raise HTTPException(status_code=409, detail=f"仍有 {len(pending)} 条AI问题未处置")
    report = build_report(case_id, task_id)
    try:
        created = database.complete_case_with_report_job(case_id, task_id, report, reviewer)
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    job_id = created.get("job_id")
    if job_id:
        config = load_ai_config(require_key=False)
        if REPORT_MANAGER.client_override is not None or not config.api_key:
            await REPORT_MANAGER.run(job_id)
        else:
            REPORT_MANAGER.start(job_id)
    version_id = created.get("report_version_id")
    stored = database.get_report(case_id, version_id) if version_id else None
    if stored:
        return stored
    return {
        **created,
        "logical_report_id": created["report_id"],
        "report_id": version_id,
        "report_version": None,
    }


@router.get("/{case_id}/reports")
def get_reports(case_id: str):
    _case_or_404(case_id)
    return database.list_reports(case_id)


@router.get("/{case_id}/reports/{report_id}")
def get_report(case_id: str, report_id: str):
    report = database.get_report(case_id, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="正式报告不存在")
    return report


@router.get("/{case_id}/reports/{report_id}/pdf")
def download_report(case_id: str, report_id: str):
    stored = database.get_report(case_id, report_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="正式报告不存在")
    sections = stored["report"].get("rendered_sections")
    content = render_document_pdf(sections) if sections else render_report_pdf(stored["report"])
    report = stored["report"]
    process = {
        "pre_registration": "预登记",
        "pre_report": "事前报告",
        "initial": "初始登记",
        "termination": "终止登记",
    }.get(report["case"].get("process"), report["case"].get("process") or "登记")
    product = report["case"].get("product_name") or report["case"].get("product_code") or "产品"
    product = re.sub(r'[\x00-\x1f\\/:*?"<>|]+', "_", product)
    filename = f"{process}_{product}_审核报告_V{stored['report_version']}.pdf"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )
