from __future__ import annotations

import asyncio
import copy
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .ai_client import AIResponse, get_ai_client, load_ai_config
from .report_prompts import (
    REPORT_PROMPT_VERSION,
    build_correction_messages,
    build_executive_summary_prefix,
    build_report_context,
    build_report_messages,
)
from .report_template_renderer import build_section_document
from .report_template_service import get_template_version
from ..storage import database


class ReportReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference_type: Literal["issue", "rule"]
    reference_id: str


class RiskAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = ""
    analysis: str = ""
    references: list[ReportReference] = Field(default_factory=list)


class RemediationSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggestion: str = ""
    priority: Literal["high", "medium", "low"] = "medium"
    references: list[ReportReference] = Field(default_factory=list)


class IncompleteRuleAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: str
    analysis: str = ""


class IncompleteAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = ""
    items: list[IncompleteRuleAnalysis] = Field(default_factory=list)


class ReportAIAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    executive_summary: str = ""
    risk_overview: str = ""
    key_risks: list[RiskAnalysis] = Field(default_factory=list)
    incomplete_analysis: IncompleteAnalysis = Field(default_factory=IncompleteAnalysis)
    remediation_suggestions: list[RemediationSuggestion] = Field(default_factory=list)

    @field_validator("incomplete_analysis", mode="before")
    @classmethod
    def normalize_legacy_incomplete_analysis(cls, value: Any) -> Any:
        if isinstance(value, str):
            return {"summary": value, "items": []}
        return value


def _validate_references(
    analysis: ReportAIAnalysis, context: dict[str, Any]
) -> None:
    allowed_issues = set(context.get("allowed_issue_ids", []))
    allowed_rules = set(context.get("allowed_rule_ids", []))
    unknown: list[str] = []
    references = [
        reference
        for item in [*analysis.key_risks, *analysis.remediation_suggestions]
        for reference in item.references
    ]
    for reference in references:
        allowed = allowed_issues if reference.reference_type == "issue" else allowed_rules
        if reference.reference_id not in allowed:
            unknown.append(f"{reference.reference_type}:{reference.reference_id}")
    for item in analysis.incomplete_analysis.items:
        if item.rule_id not in allowed_rules:
            unknown.append(f"rule:{item.rule_id}")
    if unknown:
        raise ValueError(f"模型引用了不存在或类型错误的ID：{', '.join(sorted(set(unknown)))}")


def deterministic_fallback(
    snapshot: dict[str, Any], context: dict[str, Any] | None = None
) -> ReportAIAnalysis:
    context = context or build_report_context(snapshot, "preview")
    confirmed = [
        item
        for item in context["reportable_issues"]
        if item.get("review_status") in {"adopted", "manual_confirmed"}
    ]
    high = [item for item in confirmed if item.get("risk_level") == "高风险"]
    medium = [item for item in confirmed if item.get("risk_level") == "中风险"]
    risk_overview = (
        f"已确认问题中高风险{len(high)}项、中风险{len(medium)}项，"
        f"最终审查结论为“{snapshot.get('conclusion', '')}”。"
    )
    key_risks = [
        RiskAnalysis(
            title=str(item.get("summary") or "审核问题"),
            analysis="该事项已由审查员采纳，应结合报告所列证据和依据进一步核查。",
            references=[
                ReportReference(reference_type="issue", reference_id=item["issue_id"])
            ],
        )
        for item in [*high, *medium][:5]
    ]
    suggestions = [
        RemediationSuggestion(
            suggestion=str(item.get("suggestion") or "根据问题证据和规则依据完成整改并留存材料。"),
            priority="high" if item.get("risk_level") == "高风险" else "medium",
            references=[
                ReportReference(reference_type="issue", reference_id=item["issue_id"])
            ],
        )
        for item in confirmed[:8]
    ]
    incomplete_rules = context.get("incomplete_rules", [])
    incomplete = IncompleteAnalysis(
        summary=(
            f"有 {len(incomplete_rules)} 项规则未能完整判断，报告保留其原始执行结果，需结合材料人工核查。"
            if incomplete_rules
            else ""
        ),
        items=[
            IncompleteRuleAnalysis(
                rule_id=item["rule_id"],
                analysis=str(item.get("summary") or "需结合补充材料人工核查。"),
            )
            for item in incomplete_rules
        ],
    )
    return ReportAIAnalysis(
        risk_overview=risk_overview,
        key_risks=key_risks,
        incomplete_analysis=incomplete,
        remediation_suggestions=suggestions,
    )


class ReportManager:
    def __init__(self) -> None:
        self.client_override: Any = None
        self._tasks: set[asyncio.Task] = set()

    def start(self, job_id: str) -> None:
        task = asyncio.create_task(self.run(job_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def recover_pending(self) -> None:
        database.requeue_running_report_jobs()
        for job_id in database.list_pending_report_job_ids():
            self.start(job_id)

    async def shutdown(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self, job_id: str) -> None:
        config = load_ai_config(require_key=False)
        request = {
            "prompt_version": REPORT_PROMPT_VERSION,
            "model": config.model,
            "temperature": config.temperature,
        }
        job = database.claim_report_job(job_id, request)
        if not job:
            return
        snapshot = job["deterministic_report"]
        snapshot_record = database.get_report_snapshot(job["snapshot_id"])
        snapshot_kind = str((snapshot_record or {}).get("snapshot_kind") or "preview")
        context = build_report_context(snapshot, snapshot_kind)
        messages = build_report_messages(context)
        analysis: ReportAIAnalysis | None = None
        method = "deepseek"
        note = ""
        input_tokens = 0
        output_tokens = 0
        last_error = ""
        for attempt_no in (1, 2):
            response: AIResponse | None = None
            validation_error = ""
            try:
                if not config.api_key and self.client_override is None:
                    raise RuntimeError("未配置DEEPSEEK_API_KEY")
                client = self.client_override or await get_ai_client()
                response = await client.chat(messages)
                input_tokens += response.input_tokens
                output_tokens += response.output_tokens
                candidate = ReportAIAnalysis.model_validate(response.parsed)
                _validate_references(candidate, context)
                analysis = candidate
                method = "deepseek_retry" if attempt_no > 1 else "deepseek"
            except Exception as error:
                validation_error = str(error)
                last_error = validation_error
            database.record_report_generation_attempt(
                job_id,
                attempt_no,
                REPORT_PROMPT_VERSION,
                {"model": config.model, "context": context},
                response.content if response else "",
                response.parsed if response else {},
                validation_error,
                response.input_tokens if response else 0,
                response.output_tokens if response else 0,
            )
            if analysis is not None:
                break
            if attempt_no == 1:
                messages = build_correction_messages(
                    messages,
                    response.content if response else "{}",
                    validation_error,
                    context,
                )
        if analysis is None:
            analysis = deterministic_fallback(snapshot, context)
            method = "deterministic_fallback"
            note = f"DeepSeek生成失败，已使用确定性回退：{last_error}"
        narrative = (analysis.risk_overview or analysis.executive_summary).strip()
        analysis.executive_summary = build_executive_summary_prefix(context["review_outcome"])
        if narrative:
            analysis.executive_summary += f" {narrative}"
        final_report = copy.deepcopy(snapshot)
        final_report["review_outcome"] = context["review_outcome"]
        final_report["ai_analysis"] = analysis.model_dump(mode="json")
        final_report["generation"] = {
            "method": method,
            "model": config.model if method.startswith("deepseek") else "",
            "prompt_version": REPORT_PROMPT_VERSION,
            "generated_at": time.time(),
            "note": note,
        }
        if job.get("template_version_id") and job.get("render_context_id"):
            template = get_template_version(job["template_version_id"])
            render_context = database.get_report_render_context(job["render_context_id"])
            if not template or not render_context:
                database.fail_report_job(job_id, "模板版本或渲染上下文不存在")
                return
            final_report["template"] = {
                "template_id": template["template_id"],
                "template_version_id": template["template_version_id"],
                "template_name": template["template_name"],
                "version_no": template["version_no"],
                "schema_version": template["schema_version"],
                "render_context_id": render_context["render_context_id"],
                "context_sha256": render_context["context_sha256"],
            }
            final_report["rendered_sections"] = build_section_document(
                final_report, template["definition"], render_context
            )
        try:
            database.finish_report_job(
                job_id,
                analysis.model_dump(mode="json"),
                final_report,
                model_name=config.model if method.startswith("deepseek") else "",
                generation_method=method,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                note=note,
            )
        except Exception as error:
            database.fail_report_job(job_id, str(error))


REPORT_MANAGER = ReportManager()
