from __future__ import annotations

import html
from datetime import datetime
from io import BytesIO
from typing import Any
from zoneinfo import ZoneInfo

from .report_template_service import INTERPOLATION_RE, METRIC_BY_CODE


SHANGHAI = ZoneInfo("Asia/Shanghai")
PRIORITY_LABELS = {"high": "高优先级", "medium": "中优先级", "low": "低优先级"}


def _display(value: Any, value_type: str = "") -> str:
    if value is None or value == "":
        return "-"
    if value_type == "datetime" and isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value)


def _interpolate(text: str, values: dict[str, Any]) -> str:
    return INTERPOLATION_RE.sub(lambda match: _display(values.get(match.group(1))), text)


def _priority_label(value: Any) -> str:
    text = str(value or "").strip()
    return PRIORITY_LABELS.get(text, text)


def _evidence_html(entry: dict[str, Any]) -> str:
    material = str(entry.get("material_name") or "").strip()
    location = str(entry.get("location") or "").strip()
    raw_value = str(entry.get("value") or "").strip()
    if raw_value.startswith(("缺失:", "缺失：")):
        missing_item = raw_value.split(raw_value[2], 1)[1].strip() or location or "未命名项目"
        return (
            '<div class="evidence-entry evidence-missing">'
            f'<div><span>缺失项</span><strong>{html.escape(missing_item)}</strong></div>'
            '<div><span>结果</span><strong>未识别到该项</strong></div>'
            "</div>"
        )
    rows: list[str] = []
    if material:
        rows.append(f'<div><span>材料</span><strong>{html.escape(material)}</strong></div>')
    if location:
        rows.append(f'<div><span>位置</span><strong>{html.escape(location)}</strong></div>')
    rows.append(f'<div><span>取值</span><strong>{html.escape(raw_value or "未填写")}</strong></div>')
    return f'<div class="evidence-entry">{"".join(rows)}</div>'


def _ai_values(report: dict[str, Any]) -> dict[str, Any]:
    analysis = report.get("ai_analysis") or {}
    return {f"ai_analysis.{key}": value for key, value in analysis.items()}


def build_section_document(
    report: dict[str, Any], definition: dict[str, Any], render_context: dict[str, Any]
) -> list[dict[str, Any]]:
    values = {**(render_context.get("variables") or {}), **_ai_values(report)}
    metrics = render_context.get("metrics") or {}
    output: list[dict[str, Any]] = []
    for source in definition.get("sections") or []:
        if not source.get("enabled", True):
            continue
        section_type = source.get("type")
        config = source.get("config") or {}
        item: dict[str, Any] = {
            "section_id": source.get("section_id"),
            "title": _interpolate(str(source.get("title") or ""), values),
            "type": section_type,
        }
        if section_type == "title":
            item["heading"] = _interpolate(str(config.get("title") or source.get("title") or "审核报告"), values)
            item["subtitle"] = _interpolate(str(config.get("subtitle") or ""), values)
            content: Any = item["heading"]
        elif section_type == "fact_table":
            rows = []
            for field in config.get("fields") or []:
                code = str(field.get("variable") or "")
                value_type = "datetime" if code.endswith("_at") else ""
                rows.append({"label": field.get("label") or code, "code": code, "value": values.get(code), "display": _display(values.get(code), value_type)})
            item["rows"] = rows
            content = [row["value"] for row in rows if row["value"] not in (None, "")]
        elif section_type == "metric_grid":
            cards = []
            for code in config.get("metrics") or []:
                metric = metrics.get(code) or {}
                value = metric.get("value")
                unit = metric.get("unit") or (METRIC_BY_CODE.get(code).unit if code in METRIC_BY_CODE else "")
                cards.append({**metric, "code": code, "display": "--" if value is None else f"{value}{unit if unit != '%' else '%'}"})
            item["metrics"] = cards
            content = cards
        elif section_type == "text":
            item["content"] = _interpolate(str(config.get("content") or ""), values)
            content = item["content"]
        elif section_type == "ai_narrative":
            code = str(config.get("variable") or "")
            item["variable"] = code
            item["content"] = values.get(code)
            content = item["content"]
        elif section_type in {"issue_list", "incomplete_list"}:
            code = str(config.get("collection") or "")
            item["collection"] = code
            item["items"] = list(values.get(code) or [])
            item["show_details"] = bool(config.get("show_details", True))
            content = item["items"]
        elif section_type == "comments":
            labels = {
                "comments.standard_comment": "标准化意见",
                "comments.custom_comment": "自主意见",
                "comments.incomplete_acknowledgement": "未完整判断说明",
            }
            rows = [{"label": labels.get(code, code), "code": code, "value": values.get(code), "display": _display(values.get(code))} for code in config.get("fields") or []]
            item["rows"] = rows
            content = [row["value"] for row in rows if row["value"] not in (None, "")]
        else:
            continue
        condition = source.get("show_when", "always")
        if condition == "non_empty" and not content:
            continue
        if condition == "has_items" and not isinstance(content, list):
            continue
        if condition == "has_items" and len(content) == 0:
            continue
        output.append(item)
    return output


def _issue_html(item: dict[str, Any], wrapper: str = "li", number: int | None = None) -> str:
    disposition = item.get("disposition") or {}
    labels = {"adopted": "已采纳", "ignored": "已忽略", "false_positive": "误报"}
    status = "人工新增" if item.get("source") == "manual" else labels.get(disposition.get("status"), "待处置")
    issue_id = item.get("issue_id") or item.get("manual_issue_id") or ""
    summary = item.get("issue_summary") or item.get("summary") or ""
    evidence = item.get("issue_location") or item.get("evidence") or []
    evidence_html = "".join(_evidence_html(entry) for entry in evidence)
    basis = item.get("rule_basis") or {}
    basis_text = basis.get("rule_text") or item.get("basis_text") or ""
    formula = item.get("formula_comparison") or {}
    details = ""
    if evidence_html:
        details += f'<div class="detail-group"><div class="detail-label">证据</div><div class="evidence-list">{evidence_html}</div></div>'
    if basis_text:
        details += f'<div class="detail-row"><span>依据</span><div>{html.escape(str(basis_text))}</div></div>'
    if formula:
        operands = "；".join(
            f"{entry.get('location') or '-'} = {entry.get('value') or ''}"
            for entry in formula.get("operands") or []
        )
        formula_parts = [
            f"计算公式：{formula.get('expression') or '-'}",
            f"参与字段：{operands or '-'}",
            f"计算结果：{formula.get('computed_value') or '-'}",
        ]
        if formula.get("expected_field"):
            formula_parts.append(f"填报值：{formula.get('expected_field')} = {formula.get('expected_value') or ''}")
        if formula.get("difference"):
            formula_parts.append(f"差异：{formula.get('difference')}")
        details += f'<div class="detail-row formula"><span>计算核对</span><div>{html.escape("；".join(formula_parts))}</div></div>'
    if item.get("suggestion"):
        details += f'<div class="detail-row"><span>建议</span><div>{html.escape(str(item["suggestion"]))}</div></div>'
    if disposition.get("comment"):
        details += f'<div class="detail-row review-comment"><span>处置意见</span><div>{html.escape(str(disposition["comment"]))}</div></div>'
    risk = str(item.get("risk_level") or "")
    risk_class = {"高风险": "risk-high", "中风险": "risk-medium", "低风险": "risk-low"}.get(risk, "")
    number_html = f'<span class="print-issue-number">{number}.</span>' if number is not None else ""
    return (
        f'<{wrapper} class="issue-item">'
        f'<div class="issue-meta">{number_html}'
        f'<span class="badge">{html.escape(status)}</span>'
        f'<span class="risk {risk_class}">{html.escape(risk)}</span>'
        f'<code>{html.escape(str(issue_id))}</code></div>'
        f'<h3>{html.escape(str(summary))}</h3>{details}</{wrapper}>'
    )


def _render_document_body(sections: list[dict[str, Any]], *, print_mode: bool = False) -> str:
    parts: list[str] = []
    for section in sections:
        section_type = section["type"]
        if section_type == "title":
            parts.append(f"<header><h1>{html.escape(str(section.get('heading') or ''))}</h1><p>{html.escape(str(section.get('subtitle') or ''))}</p></header>")
            continue
        title = html.escape(str(section.get("title") or ""))
        if section_type in {"fact_table", "comments"}:
            body = "".join(f"<tr><th>{html.escape(str(row['label']))}</th><td>{html.escape(str(row['display']))}</td></tr>" for row in section.get("rows") or [])
            parts.append(f"<section><h2>{title}</h2><table>{body}</table></section>")
        elif section_type == "metric_grid":
            cards = section.get("metrics") or []
            if print_mode:
                rows = []
                for offset in range(0, len(cards), 4):
                    cells = [
                        f'<td><strong>{html.escape(str(card.get("display", "--")))}</strong><span>{html.escape(str(card.get("name") or card.get("code") or ""))}</span></td>'
                        for card in cards[offset:offset + 4]
                    ]
                    cells.extend('<td class="metric-empty"></td>' for _ in range(4 - len(cells)))
                    rows.append(f'<tr>{"".join(cells)}</tr>')
                parts.append(f'<section class="metric-section"><h2>{title}</h2><table class="metric-table"><tbody>{"".join(rows)}</tbody></table></section>')
            else:
                body = "".join(f"<div class=\"metric\"><strong>{html.escape(str(card.get('display', '--')))}</strong><span>{html.escape(str(card.get('name') or card.get('code') or ''))}</span></div>" for card in cards)
                parts.append(f"<section><h2>{title}</h2><div class=\"metrics\">{body}</div></section>")
        elif section_type in {"text"}:
            parts.append(f"<section><h2>{title}</h2><p>{html.escape(str(section.get('content') or '-'))}</p></section>")
        elif section_type == "ai_narrative":
            content = section.get("content")
            if isinstance(content, list):
                entries = []
                priority_order = {"high": 0, "medium": 1, "low": 2}
                ordered_content = sorted(
                    enumerate(content),
                    key=lambda pair: (
                        priority_order.get(str(pair[1].get("priority") or ""), 3)
                        if isinstance(pair[1], dict)
                        else 3,
                        pair[0],
                    ),
                )
                for _, entry in ordered_content:
                    if isinstance(entry, dict):
                        value = entry.get("analysis") or entry.get("suggestion") or entry.get("title") or ""
                        priority = str(entry.get("priority") or "")
                        heading = entry.get("title") or _priority_label(priority) or ""
                        priority_class = f" priority-{priority}" if priority in PRIORITY_LABELS else ""
                        entries.append(f'<li class="narrative-item{priority_class}"><strong>{html.escape(str(heading))}</strong>{"：" if heading else ""}{html.escape(str(value))}</li>')
                    else:
                        entries.append(f'<li class="narrative-item">{html.escape(str(entry))}</li>')
                body = f'<ul class="narrative-list">{"".join(entries)}</ul>'
            elif isinstance(content, dict):
                body = f"<p>{html.escape(str(content.get('summary') or ''))}</p>"
            else:
                body = f"<p>{html.escape(str(content or '-'))}</p>"
            parts.append(f"<section><h2>{title}</h2>{body}</section>")
        elif section_type == "issue_list":
            items = section.get("items") or []
            if print_mode:
                blocks: list[str] = []
                rows: list[str] = []

                def flush_rows() -> None:
                    if rows:
                        blocks.append(f'<table class="issues-table"><tbody>{"".join(rows)}</tbody></table>')
                        rows.clear()

                for index, item in enumerate(items, 1):
                    section_heading = f'<h2 class="issues-title">{title}（{len(items)}）</h2>' if index == 1 else ""
                    if len(str(item)) > 2400:
                        flush_rows()
                        blocks.append(
                            f'<div class="long-issue">{section_heading}{_issue_html(item, "div", index)}</div>'
                        )
                        continue
                    rows.append(
                        f'<tr class="issue-row"><td>{section_heading}'
                        f'{_issue_html(item, "div", index)}</td></tr>'
                    )
                flush_rows()
                parts.append(f'<section class="issues-section">{"".join(blocks)}</section>')
            else:
                parts.append(f"<section><h2>{title}（{len(items)}）</h2><ol class=\"issues\">{''.join(_issue_html(item) for item in items)}</ol></section>")
        elif section_type == "incomplete_list":
            body = "".join(f"<li><strong>{html.escape(str(item.get('rule_id') or ''))}</strong>：{html.escape(str(item.get('summary') or item.get('error') or '无法完整判断'))}</li>" for item in section.get("items") or [])
            parts.append(f"<section><h2>{title}（{len(section.get('items') or [])}）</h2><ol class=\"issues\">{body}</ol></section>")
    return "".join(parts)


def render_document_html(sections: list[dict[str, Any]]) -> str:
    body = _render_document_body(sections)
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
    *{box-sizing:border-box}html{background:#fff}body{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;max-width:1040px;margin:0 auto;padding:42px 44px 56px;color:#172033;line-height:1.72;overflow-wrap:anywhere}header{border-bottom:2px solid #344054;padding-bottom:22px}header h1{margin:0;font-size:30px;line-height:1.3;letter-spacing:0}header p{margin:10px 0 0;color:#667085}section{margin-top:34px}h2{margin:0 0 16px;font-size:20px;line-height:1.4;letter-spacing:0}table{border-collapse:collapse;width:100%;table-layout:fixed}th,td{border:1px solid #d0d5dd;padding:10px 14px;text-align:left;vertical-align:top}th{width:150px;background:#f5f6f8;font-weight:600}.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr));border:1px solid #d0d5dd}.metric{min-width:0;padding:16px 10px;text-align:center;border-right:1px solid #eaecf0}.metric:last-child{border-right:0}.metric strong,.metric span{display:block}.metric strong{font-size:22px;line-height:1.3}.metric span{margin-top:4px;font-size:12px;color:#667085}.narrative-list{list-style:none;margin:0;padding:0}.narrative-item{padding:8px 0;color:#344054}.narrative-item strong{color:#172033}.priority-high strong{color:#b42318}.priority-medium strong{color:#b54708}.priority-low strong{color:#475467}.issues{margin:0;padding-left:30px}.issue-item{padding:18px 0 22px;border-bottom:1px solid #dfe3eb}.issue-item::marker{font-weight:600;color:#475467}.issue-meta{display:flex;align-items:center;gap:8px;min-height:26px;flex-wrap:wrap}.issue-meta code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:#667085;font-size:12px}.badge,.risk{display:inline-flex;align-items:center;min-height:24px;padding:2px 8px;border-radius:3px;font-size:12px;line-height:1.4}.badge{background:#eef2f6;color:#344054}.risk{background:#f2f4f7;color:#475467}.risk-high{background:#fef3f2;color:#b42318}.risk-medium{background:#fffaeb;color:#b54708}.risk-low{background:#f2f4f7;color:#475467}.issue-item h3{margin:10px 0 0;font-size:16px;line-height:1.65;letter-spacing:0}.detail-group,.detail-row{margin-top:14px;font-size:14px;color:#475467}.detail-label,.detail-row>span{display:block;margin-bottom:6px;color:#344054;font-weight:600}.detail-row>div{white-space:pre-wrap}.evidence-list{display:grid;gap:8px}.evidence-entry{padding:10px 12px;border-left:3px solid #98a2b3;background:#f8f9fb}.evidence-entry>div{display:grid;grid-template-columns:52px minmax(0,1fr);gap:8px}.evidence-entry>div+div{margin-top:3px}.evidence-entry span{color:#667085}.evidence-entry strong{font-weight:500;color:#344054}.evidence-missing{border-left-color:#d92d20;background:#fffbfa}.review-comment{padding:10px 12px;background:#f8f9fb}.formula{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px}
    @media(max-width:640px){body{padding:24px 18px 36px}header h1{font-size:24px}section{margin-top:28px}th{width:100px}th,td{padding:8px 10px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.metric{border-bottom:1px solid #eaecf0}.issues{padding-left:24px}.evidence-entry>div{grid-template-columns:44px minmax(0,1fr)}}
    </style></head><body>""" + body + "</body></html>"


def render_document_pdf(sections: list[dict[str, Any]]) -> bytes:
    import fitz

    page_rect = fitz.paper_rect("a4")
    margin_x = 46
    content_rect = fitz.Rect(margin_x, 48, page_rect.width - margin_x, page_rect.height - 48)
    print_css = """
      * { box-sizing: border-box; }
      body { margin: 0; color: #172033; font-family: sans-serif; font-size: 9.5pt; line-height: 1.5; }
      header { border-bottom: 1.5pt solid #344054; padding-bottom: 12pt; }
      header h1 { margin: 0; font-size: 18pt; line-height: 1.25; }
      header p { margin: 5pt 0 0; color: #667085; }
      section { margin-top: 15pt; }
      h2 { margin: 0 0 8pt; font-size: 12.5pt; line-height: 1.3; page-break-after: avoid; }
      h3 { margin: 5pt 0 0; font-size: 10pt; line-height: 1.45; }
      p { margin: 0; }
      table { width: 100%; border-collapse: collapse; }
      th, td { border: 0.6pt solid #cfd5df; padding: 5pt 7pt; text-align: left; vertical-align: top; }
      th { width: 92pt; background: #f4f6f8; font-weight: bold; }
      .metric-section { page-break-inside: avoid; }
      .metric-table { table-layout: fixed; }
      .metric-table td { width: 25%; padding: 7pt 4pt; text-align: center; }
      .metric-table strong, .metric-table span { display: block; }
      .metric-table strong { font-size: 13pt; }
      .metric-table span { margin-top: 2pt; color: #667085; font-size: 7.5pt; }
      .metric-empty { background: #fff; }
      .narrative-list { margin: 0; padding: 0; list-style: none; }
      .narrative-item { margin: 0; padding: 3pt 0; }
      .priority-high strong { color: #b42318; }
      .priority-medium strong { color: #b54708; }
      .priority-low strong { color: #475467; }
      .issues { margin: 0; padding-left: 20pt; }
      .issues-table, .issues-table tbody { width: 100%; border: 0; }
      .issues-table td { border: 0; padding: 0; }
      .issues-title { margin: 0 0 5pt; }
      .issue-row { page-break-inside: avoid; break-inside: avoid; }
      .issue-item { padding: 8pt 0 10pt; border-bottom: 0.6pt solid #dfe3eb; page-break-inside: avoid; break-inside: avoid; }
      .long-issue .issue-item { page-break-inside: auto; break-inside: auto; }
      .issue-meta { margin-bottom: 3pt; }
      .print-issue-number { display: inline-block; margin-right: 7pt; font-weight: bold; }
      .badge, .risk { display: inline-block; margin-right: 5pt; padding: 1.5pt 5pt; background: #eef2f6; font-size: 7.5pt; }
      .risk-high { color: #b42318; background: #fef3f2; }
      .risk-medium { color: #b54708; background: #fffaeb; }
      .risk-low { color: #475467; background: #f2f4f7; }
      .issue-meta code { color: #667085; font-family: monospace; font-size: 7.5pt; }
      .detail-group, .detail-row { margin-top: 6pt; color: #475467; font-size: 8.3pt; }
      .detail-label, .detail-row > span { display: block; margin-bottom: 2pt; color: #344054; font-weight: bold; }
      .evidence-entry { margin-top: 3pt; padding: 5pt 7pt; border-left: 2pt solid #98a2b3; background: #f8f9fb; page-break-inside: avoid; }
      .evidence-entry > div { margin-top: 1pt; }
      .evidence-entry span { display: inline-block; width: 38pt; color: #667085; }
      .evidence-entry strong { color: #344054; font-weight: normal; }
      .evidence-missing { border-left-color: #d92d20; background: #fffbfa; }
      .review-comment { padding: 5pt 7pt; background: #f8f9fb; }
      .formula { font-family: monospace; font-size: 7.8pt; }
    """
    story = fitz.Story(
        html=f"<html><body>{_render_document_body(sections, print_mode=True)}</body></html>",
        user_css=print_css,
        em=10,
    )
    stream = BytesIO()
    writer = fitz.DocumentWriter(stream)
    more = True
    page_count = 0
    while more:
        device = writer.begin_page(page_rect)
        more, _ = story.place(content_rect)
        story.draw(device)
        writer.end_page()
        page_count += 1
        if page_count > 500:
            writer.close()
            raise RuntimeError("报告内容超过500页，PDF生成已终止")
    writer.close()

    document = fitz.open(stream=stream.getvalue(), filetype="pdf")
    for page_number, page in enumerate(document, 1):
        page.insert_font(fontname="china-s")
        page.draw_line((margin_x, 36), (page_rect.width - margin_x, 36), color=(0.78, 0.80, 0.84), width=0.5)
        page.insert_text((margin_x, 27), "信托产品登记审核报告", fontname="china-s", fontsize=8, color=(0.28, 0.32, 0.40))
        page.draw_line((margin_x, page_rect.height - 36), (page_rect.width - margin_x, page_rect.height - 36), color=(0.78, 0.80, 0.84), width=0.5)
        page.insert_textbox(
            fitz.Rect(margin_x, page_rect.height - 31, page_rect.width - margin_x, page_rect.height - 16),
            f"第 {page_number} 页 / 共 {len(document)} 页",
            fontname="china-s",
            fontsize=8,
            color=(0.40, 0.44, 0.52),
            align=fitz.TEXT_ALIGN_RIGHT,
        )
    content = document.tobytes(garbage=4, deflate=True, deflate_fonts=True, use_objstms=1)
    document.close()
    return content
