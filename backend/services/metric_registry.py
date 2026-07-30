from __future__ import annotations

from dataclasses import asdict, dataclass


METRIC_DEFINITION_VERSION = "1.0"


@dataclass(frozen=True)
class MetricDefinition:
    code: str
    name: str
    topic: str
    description: str
    formula: str
    unit: str
    time_field: str
    dimensions: tuple[str, ...]
    version: str = METRIC_DEFINITION_VERSION

    def as_dict(self) -> dict[str, object]:
        item = asdict(self)
        item["dimensions"] = list(self.dimensions)
        return item


COMMON_DIMENSIONS = ("process", "institution_name", "reviewer")


def _metric(
    code: str,
    name: str,
    topic: str,
    description: str,
    formula: str,
    unit: str = "项",
    time_field: str = "review_cases.created_at",
    dimensions: tuple[str, ...] = COMMON_DIMENSIONS,
) -> MetricDefinition:
    return MetricDefinition(
        code, name, topic, description, formula, unit, time_field, dimensions
    )


METRIC_DEFINITIONS = (
    _metric("case.created_count", "创建案件数", "案件", "统计期间内创建的审核案件数量。", "COUNT(review_cases)", "件"),
    _metric("case.completed_count", "完成案件数", "案件", "统计期间创建且已完成人工审查的案件数量。", "COUNT(workflow_status=completed)", "件"),
    _metric("case.completion_rate", "案件完成率", "案件", "完成案件占创建案件的比例。", "完成案件数 / 创建案件数", "%"),
    _metric("case.pending_review_count", "待人工审查数", "案件", "统计期间创建且当前处于待人工审查状态的案件数量。", "COUNT(workflow_status=pending_review)", "件"),
    _metric("case.execution_abnormal_count", "执行异常数", "案件", "统计期间创建且当前执行异常的案件数量。", "COUNT(workflow_status=execution_abnormal)", "件"),
    _metric("case.high_risk_rate", "高风险案件率", "案件", "有可读结果案件中总体风险为高风险的比例。", "高风险案件数 / 有可读结果案件数", "%"),
    _metric("review.ai_issue_count", "AI提示数", "审核质量", "各次审核运行产生的AI问题数量。", "COUNT(issues)", "项", "tasks.created_at"),
    _metric("review.confirmed_issue_count", "人工确认问题数", "审核质量", "已采纳AI问题与人工新增问题的合计。", "采纳AI问题数 + 人工新增问题数", "项", "tasks.created_at"),
    _metric("review.adoption_rate", "AI提示采纳率", "审核质量", "已处置AI提示中被采纳的比例。", "采纳数 / 已处置AI提示数", "%", "tasks.created_at"),
    _metric("review.ignored_rate", "AI提示忽略率", "审核质量", "已处置AI提示中被忽略的比例。", "忽略数 / 已处置AI提示数", "%", "tasks.created_at"),
    _metric("review.false_positive_rate", "AI提示误报率", "审核质量", "已处置AI提示中判定误报的比例。", "误报数 / 已处置AI提示数", "%", "tasks.created_at"),
    _metric("review.manual_issue_count", "人工新增问题数", "审核质量", "审查员补充创建的问题数量。", "COUNT(manual_issues)", "项", "tasks.created_at"),
    _metric("review.incomplete_rate", "未完整判断率", "审核质量", "未完整判断和执行错误的规则结果占全部规则结果的比例。", "(undetermined + error) / 全部规则结果", "%", "tasks.created_at"),
    _metric("review.ai_duration_avg", "AI执行平均时长", "审核效率", "有开始和结束时间的审核运行平均执行时长。", "AVG(tasks.finished_at - tasks.started_at)", "秒", "tasks.created_at"),
    _metric("review.human_duration_avg", "人工审查平均时长", "审核效率", "已完成案件从首次人工操作到完成审查的平均时长。", "AVG(closed_at - review_started_at)", "秒"),
    _metric("review.total_duration_avg", "案件总处理时长", "审核效率", "已完成案件从创建到完成审查的平均时长。", "AVG(closed_at - created_at)", "秒"),
    _metric("review.pending_age_avg", "待审平均时长", "审核效率", "待人工审查案件从AI运行结束到当前的平均时长。", "AVG(now - latest_task.finished_at)", "秒"),
    _metric("rule.execution_count", "规则执行次数", "规则效能", "规则在审核运行中的执行次数。", "COUNT(rule_results)", "次", "tasks.created_at", (*COMMON_DIMENSIONS, "rule_id", "execution_method")),
    _metric("rule.hit_rate", "规则问题命中率", "规则效能", "有确定结论的规则执行中产生问题的比例。", "failed / (passed + failed)", "%", "tasks.created_at", (*COMMON_DIMENSIONS, "rule_id", "execution_method")),
    _metric("rule.adoption_rate", "规则问题采纳率", "规则效能", "规则产生且已处置的问题中被采纳的比例。", "采纳数 / 已处置问题数", "%", "tasks.created_at", (*COMMON_DIMENSIONS, "rule_id", "execution_method")),
    _metric("rule.false_positive_rate", "规则问题误报率", "规则效能", "规则产生且已处置的问题中判定误报的比例。", "误报数 / 已处置问题数", "%", "tasks.created_at", (*COMMON_DIMENSIONS, "rule_id", "execution_method")),
    _metric("rule.incomplete_rate", "规则未完整判断率", "规则效能", "规则执行结果为undetermined或error的比例。", "(undetermined + error) / 全部执行", "%", "tasks.created_at", (*COMMON_DIMENSIONS, "rule_id", "execution_method")),
    _metric("rule.error_rate", "规则执行错误率", "规则效能", "规则执行结果为error的比例。", "error / 全部执行", "%", "tasks.created_at", (*COMMON_DIMENSIONS, "rule_id", "execution_method")),
    _metric("rule.duration_avg", "规则平均耗时", "规则效能", "规则单次执行的平均耗时。", "AVG(duration_seconds)", "秒", "tasks.created_at", (*COMMON_DIMENSIONS, "rule_id", "execution_method")),
    _metric("report.generated_count", "报告生成数", "报告服务", "统计期间创建的报告生成任务数量。", "COUNT(report_generation_jobs)", "次", "report_generation_jobs.created_at"),
    _metric("report.published_count", "报告发布数", "报告服务", "对应生成任务创建于统计期间且已发布的报告版本数量。", "COUNT(report_versions.status in published|superseded)", "份", "report_generation_jobs.created_at"),
    _metric("report.generation_success_rate", "报告生成成功率", "报告服务", "已结束生成任务中成功任务的比例。", "succeeded / (succeeded + failed)", "%", "report_generation_jobs.created_at"),
    _metric("report.fallback_rate", "确定性回退率", "报告服务", "成功生成任务中使用确定性回退的比例。", "deterministic_fallback / succeeded", "%", "report_generation_jobs.created_at"),
    _metric("report.retry_rate", "报告重试率", "报告服务", "生成尝试次数大于1的任务比例。", "attempt_count > 1 / 全部生成任务", "%", "report_generation_jobs.created_at"),
    _metric("report.duration_avg", "报告生成平均时长", "报告服务", "已结束报告生成任务的平均耗时。", "AVG(finished_at - started_at)", "秒", "report_generation_jobs.created_at"),
    _metric("report.input_tokens", "报告输入Token", "报告服务", "报告生成任务消耗的输入Token总量。", "SUM(input_tokens)", "Token", "report_generation_jobs.created_at"),
    _metric("report.output_tokens", "报告输出Token", "报告服务", "报告生成任务消耗的输出Token总量。", "SUM(output_tokens)", "Token", "report_generation_jobs.created_at"),
    _metric("report.preview_count", "报告预览数", "报告服务", "统计期间HTML报告预览次数。", "COUNT(action=html_preview)", "次", "report_access_logs.created_at"),
    _metric("report.download_count", "报告下载数", "报告服务", "统计期间PDF报告下载次数。", "COUNT(action=pdf_download)", "次", "report_access_logs.created_at"),
)


METRIC_BY_CODE = {item.code: item for item in METRIC_DEFINITIONS}


def list_metric_definitions(topic: str = "", keyword: str = "") -> list[dict[str, object]]:
    needle = keyword.strip().lower()
    return [
        item.as_dict()
        for item in METRIC_DEFINITIONS
        if (not topic or item.topic == topic)
        and (
            not needle
            or needle in item.code.lower()
            or needle in item.name.lower()
            or needle in item.description.lower()
        )
    ]
