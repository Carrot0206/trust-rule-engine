from __future__ import annotations

from typing import Any, Optional
from urllib.parse import unquote

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from ..services.case_service import build_report
from ..services.report_engine import deterministic_fallback
from ..services.report_prompts import build_report_context
from ..services.report_template_renderer import build_section_document, render_document_html
from ..services.report_template_service import (
    REPORT_TYPE, archive_template, create_draft, create_template, delete_draft,
    get_template, get_template_version, list_templates, publish_template,
    resolve_render_context, save_draft, update_template, validate_template,
    variable_catalog,
)
from ..storage import database


router = APIRouter(prefix="/api/rule-engine/report-templates", tags=["report-templates"])


class TemplateCreateInput(BaseModel):
    template_code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    process: str
    report_type: str = REPORT_TYPE
    definition: Optional[dict[str, Any]] = None


class TemplateUpdateInput(BaseModel):
    template_code: Optional[str] = Field(default=None, min_length=1, max_length=80)
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)


class DraftCreateInput(BaseModel):
    source_version_id: str


class DraftSaveInput(BaseModel):
    definition: dict[str, Any]
    expected_version: int = Field(ge=1)


class ValidateInput(BaseModel):
    definition: Optional[dict[str, Any]] = None


class PreviewInput(BaseModel):
    case_id: str
    task_id: Optional[str] = None
    definition: Optional[dict[str, Any]] = None


def _reviewer(value: Optional[str]) -> str:
    reviewer = unquote(value or "").strip()
    if not reviewer:
        raise HTTPException(status_code=400, detail="请提供 X-Reviewer-Name 审查员姓名")
    return reviewer


def _template_or_404(template_id: str) -> dict[str, Any]:
    item = get_template(template_id)
    if item is None:
        raise HTTPException(status_code=404, detail="模板不存在")
    return item


def _version_or_404(template_id: str, version_id: str) -> dict[str, Any]:
    item = get_template_version(version_id)
    if item is None or item["template_id"] != template_id:
        raise HTTPException(status_code=404, detail="模板版本不存在")
    return item


@router.get("")
def list_report_templates(
    process: str = "", status: str = "", keyword: str = "",
    page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100),
):
    return list_templates(process=process, status=status, keyword=keyword, page=page, page_size=page_size)


@router.post("")
def create_report_template(
    payload: TemplateCreateInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name)
    if payload.report_type != REPORT_TYPE:
        raise HTTPException(status_code=422, detail="第一版仅支持单案件审核报告")
    try:
        return create_template(payload.model_dump(), reviewer)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/variables")
def get_variables(process: str = "", report_type: str = REPORT_TYPE):
    try:
        return variable_catalog(process, report_type)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/{template_id}")
def get_report_template(template_id: str):
    return _template_or_404(template_id)


@router.patch("/{template_id}")
def patch_report_template(
    template_id: str, payload: TemplateUpdateInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    _reviewer(reviewer_name); _template_or_404(template_id)
    try:
        return update_template(template_id, payload.model_dump(exclude_none=True))
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (KeyError, RuntimeError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/{template_id}/versions")
def copy_template_version(
    template_id: str, payload: DraftCreateInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name); _template_or_404(template_id)
    try:
        return create_draft(template_id, payload.source_version_id, reviewer)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.put("/{template_id}/versions/{version_id}")
def put_template_version(
    template_id: str, version_id: str, payload: DraftSaveInput,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    _reviewer(reviewer_name); _version_or_404(template_id, version_id)
    try:
        return save_draft(template_id, version_id, payload.definition, payload.expected_version)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.delete("/{template_id}/versions/{version_id}")
def delete_template_version(
    template_id: str, version_id: str,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    _reviewer(reviewer_name); _template_or_404(template_id)
    try:
        if not delete_draft(template_id, version_id):
            raise HTTPException(status_code=404, detail="模板版本不存在")
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"deleted": True, "template_version_id": version_id}


@router.post("/{template_id}/versions/{version_id}/validate")
def validate_template_version(template_id: str, version_id: str, payload: ValidateInput):
    template = _template_or_404(template_id); version = _version_or_404(template_id, version_id)
    return validate_template(payload.definition or version["definition"], template["process"], template["report_type"])


@router.post("/{template_id}/versions/{version_id}/preview")
def preview_template_version(template_id: str, version_id: str, payload: PreviewInput):
    template = _template_or_404(template_id); version = _version_or_404(template_id, version_id)
    case = database.get_case(payload.case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")
    if case["process"] != template["process"]:
        raise HTTPException(status_code=409, detail="模板不适用于该案件流程")
    task_id = payload.task_id or case["latest_task_id"]
    try:
        snapshot = build_report(payload.case_id, task_id)
        definition = payload.definition or version["definition"]
        context = resolve_render_context(snapshot, definition, case.get("reviewer") or "预览")
        analysis = deterministic_fallback(snapshot, build_report_context(snapshot, "preview"))
        report = {**snapshot, "ai_analysis": analysis.model_dump(mode="json")}
        sections = build_section_document(report, definition, context)
        return {"sections": sections, "html": render_document_html(sections), "validation": validate_template(definition, template["process"])}
    except (KeyError, ValueError, RuntimeError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/{template_id}/versions/{version_id}/publish")
def publish_template_version(
    template_id: str, version_id: str,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    reviewer = _reviewer(reviewer_name); _version_or_404(template_id, version_id)
    try:
        return publish_template(template_id, version_id, reviewer)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (KeyError, RuntimeError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/{template_id}/archive")
def archive_report_template(
    template_id: str,
    reviewer_name: Optional[str] = Header(default=None, alias="X-Reviewer-Name"),
):
    _reviewer(reviewer_name); _template_or_404(template_id)
    try:
        return archive_template(template_id)
    except (KeyError, RuntimeError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
