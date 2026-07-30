from __future__ import annotations

import json
from typing import Any


REPORT_PROMPT_VERSION = "report_analysis_v2"


def _issue_id(issue: dict[str, Any]) -> str:
    return str(issue.get("issue_id") or issue.get("manual_issue_id") or "")


def review_outcome_from_snapshot(snapshot: dict[str, Any]) -> dict[str, int]:
    issues = snapshot.get("issues", [])
    ai_issues = [item for item in issues if item.get("source") == "ai"]
    manual_issues = [item for item in issues if item.get("source") == "manual"]
    adopted_ai = [
        item for item in ai_issues
        if (item.get("disposition") or {}).get("status") == "adopted"
    ]
    ignored = [
        item for item in ai_issues
        if (item.get("disposition") or {}).get("status") == "ignored"
    ]
    false_positives = [
        item for item in ai_issues
        if (item.get("disposition") or {}).get("status") == "false_positive"
    ]
    pending = [item for item in ai_issues if not item.get("disposition")]
    return {
        "ai_detected_count": len(ai_issues),
        "adopted_ai_count": len(adopted_ai),
        "manual_issue_count": len(manual_issues),
        "confirmed_issue_count": len(adopted_ai) + len(manual_issues),
        "ignored_count": len(ignored),
        "false_positive_count": len(false_positives),
        "pending_count": len(pending),
        "incomplete_count": len(snapshot.get("incomplete_results", [])),
    }


def build_executive_summary_prefix(outcome: dict[str, int]) -> str:
    text = (
        f"本次AI审核共提示{outcome['ai_detected_count']}项疑点。"
        f"经人工复核，确认{outcome['confirmed_issue_count']}项问题"
    )
    if outcome["manual_issue_count"]:
        text += f"（其中人工新增{outcome['manual_issue_count']}项）"
    text += (
        f"，{outcome['ignored_count']}项忽略、"
        f"{outcome['false_positive_count']}项判定为误报"
    )
    if outcome["pending_count"]:
        text += f"，仍有{outcome['pending_count']}项待人工处置"
    text += f"；另有{outcome['incomplete_count']}项未完整判断。"
    return text


def build_report_context(
    snapshot: dict[str, Any], snapshot_kind: str = "preview"
) -> dict[str, Any]:
    reportable_issues: list[dict[str, Any]] = []
    ignored_count = 0
    false_positive_count = 0
    for issue in snapshot.get("issues", []):
        disposition = issue.get("disposition") or {}
        status = disposition.get("status")
        source = issue.get("source")
        if status == "ignored":
            ignored_count += 1
            continue
        if status == "false_positive":
            false_positive_count += 1
            continue
        if snapshot_kind == "final" and status != "adopted" and source != "manual":
            continue
        issue_id = _issue_id(issue)
        if not issue_id:
            continue
        reportable_issues.append(
            {
                "issue_id": issue_id,
                "source": source,
                "review_status": "manual_confirmed" if source == "manual" else (status or "pending"),
                "risk_level": issue.get("risk_level", ""),
                "review_dimension": issue.get("review_dimension", ""),
                "summary": issue.get("issue_summary") or issue.get("summary") or "",
                "suggestion": issue.get("suggestion", ""),
                "evidence": issue.get("issue_location") or issue.get("evidence") or [],
                "formula_comparison": issue.get("formula_comparison"),
            }
        )
    incomplete_rules = [
        {
            "rule_id": str(item.get("rule_id") or ""),
            "status": item.get("status", ""),
            "summary": item.get("summary") or item.get("error") or "无法完整判断",
        }
        for item in snapshot.get("incomplete_results", [])
        if item.get("rule_id")
    ]
    outcome = review_outcome_from_snapshot(snapshot)
    return {
        "context_schema_version": "ReportGenerationContextV2",
        "generation_mode": "final" if snapshot_kind == "final" else "preview",
        "case": snapshot.get("case", {}),
        "run": snapshot.get("run", {}),
        "conclusion": snapshot.get("conclusion", ""),
        "overall_risk": snapshot.get("overall_risk", ""),
        "statistics": snapshot.get("statistics", {}),
        "review_outcome": outcome,
        "comments": snapshot.get("comments", {}),
        "reportable_issues": reportable_issues,
        "excluded_issues": {
            "ignored_count": ignored_count,
            "false_positive_count": false_positive_count,
        },
        "incomplete_rules": incomplete_rules,
        "allowed_issue_ids": [item["issue_id"] for item in reportable_issues],
        "allowed_rule_ids": [item["rule_id"] for item in incomplete_rules],
    }


def build_report_messages(context: dict[str, Any]) -> list[dict[str, str]]:
    allowed_issue_ids = json.dumps(context["allowed_issue_ids"], ensure_ascii=False)
    allowed_rule_ids = json.dumps(context["allowed_rule_ids"], ensure_ascii=False)
    system = f"""你是信托产品登记审核报告分析助手。
你只能依据输入的ReportGenerationContextV2撰写分析，不得改变人工处置、风险等级、统计指标或总体结论。
不得补充输入中不存在的事实、法规、证据或编号。

允许引用的问题ID只有：{allowed_issue_ids}
允许引用的未完整判断规则ID只有：{allowed_rule_ids}

引用规则：
1. reference_type=issue时，reference_id必须来自允许引用的问题ID。
2. reference_type=rule时，reference_id必须来自允许引用的未完整判断规则ID。
3. 禁止自行创建、改写或重新编号ID；禁止将rule_id作为issue引用。
4. ignored和false_positive问题不得作为关键风险或整改依据。
5. 当某类允许ID为空时，不得生成该类型引用。
6. 未完整判断事项必须使用rule引用，不得生成AI-xxxx等替代编号。
7. risk_overview只概括已确认问题涉及的风险主题和后续动作，不得重复或改写数量统计。
8. generation_mode=preview时，review_status=pending的问题必须表述为“待人工确认”，不得写成已确认问题。

仅输出一个JSON对象，结构如下：
{{
  "risk_overview": "不包含数量统计的风险概括；无已确认问题时可为空",
  "key_risks": [{{
    "title": "风险主题",
    "analysis": "分析",
    "references": [{{"reference_type":"issue|rule","reference_id":"白名单中的原始ID"}}]
  }}],
  "incomplete_analysis": {{
    "summary": "未完整判断总体影响，无则为空字符串",
    "items": [{{"rule_id":"允许引用的规则ID","analysis":"影响分析"}}]
  }},
  "remediation_suggestions": [{{
    "suggestion": "整改建议",
    "priority": "high|medium|low",
    "references": [{{"reference_type":"issue|rule","reference_id":"白名单中的原始ID"}}]
  }}]
}}"""
    user = "请分析以下ReportGenerationContextV2：\n" + json.dumps(
        context, ensure_ascii=False, separators=(",", ":")
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def build_correction_messages(
    messages: list[dict[str, str]],
    response_text: str,
    error: str,
    context: dict[str, Any],
) -> list[dict[str, str]]:
    correction = f"""上次输出未通过校验：{error}
合法问题ID：{json.dumps(context['allowed_issue_ids'], ensure_ascii=False)}
合法规则ID：{json.dumps(context['allowed_rule_ids'], ensure_ascii=False)}
请修正所有引用并重新输出完整JSON。不得创建新ID，不要解释。"""
    return [
        *messages,
        {"role": "assistant", "content": response_text or "{}"},
        {"role": "user", "content": correction},
    ]
