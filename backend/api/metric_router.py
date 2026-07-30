from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ..services import metric_service


router = APIRouter(prefix="/api/rule-engine/metrics", tags=["metric-center"])


def _filters(
    date_from: str,
    date_to: str,
    process: str,
    institution_name: str,
    reviewer: str,
) -> metric_service.MetricFilters:
    try:
        return metric_service.metric_filters(
            date_from, date_to, process, institution_name, reviewer
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/definitions")
def get_definitions(topic: str = "", keyword: str = ""):
    return metric_service.definitions(topic, keyword)


@router.get("/overview")
def get_overview(
    date_from: str = "",
    date_to: str = "",
    process: str = "",
    institution_name: str = "",
    reviewer: str = "",
):
    return metric_service.overview(
        _filters(date_from, date_to, process, institution_name, reviewer)
    )


@router.get("/trends")
def get_trends(
    metric_codes: str = "",
    granularity: str = "day",
    date_from: str = "",
    date_to: str = "",
    process: str = "",
    institution_name: str = "",
    reviewer: str = "",
):
    try:
        return metric_service.trends(
            _filters(date_from, date_to, process, institution_name, reviewer),
            [item.strip() for item in metric_codes.split(",") if item.strip()],
            granularity,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/rules")
def get_rule_metrics(
    execution_method: str = "",
    keyword: str = "",
    sort_by: str = "rule.execution_count",
    sort_order: str = "desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    date_from: str = "",
    date_to: str = "",
    process: str = "",
    institution_name: str = "",
    reviewer: str = "",
):
    try:
        return metric_service.rule_metrics(
            _filters(date_from, date_to, process, institution_name, reviewer),
            execution_method=execution_method,
            keyword=keyword,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            page_size=page_size,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/reports")
def get_report_metrics(
    date_from: str = "",
    date_to: str = "",
    process: str = "",
    institution_name: str = "",
    reviewer: str = "",
):
    return metric_service.report_metrics(
        _filters(date_from, date_to, process, institution_name, reviewer)
    )


@router.get("/filters")
def get_filter_options():
    return metric_service.filter_options()
