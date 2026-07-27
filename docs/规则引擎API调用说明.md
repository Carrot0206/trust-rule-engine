# 信托登记规则引擎 API 调用说明

## 1. 基本信息

- 服务地址：`http://192.168.21.103:28101`
- API前缀：`/api/rule-engine`
- 请求和响应字符集：UTF-8
- JSON请求头：`Content-Type: application/json`
- 当前部署未启用身份认证，仅应在公司内网使用，不应直接暴露到公网。

推荐调用流程：

1. 调用健康检查确认服务和AI配置状态。
2. 逐个上传申请材料，取得 `file_id`。
3. 确认每份材料的 `parse_status` 为 `已解析`。
4. 使用材料ID创建异步审核任务。
5. 根据 `task_id` 轮询审核状态，或订阅SSE事件。
6. 任务结束后获取完整审核结果。
7. 按 `case_id` 保存人工处置与意见，完成审查后下载正式报告 PDF。

## 2. 枚举值

### 2.1 登记流程 `process`

| 值 | 含义 |
| --- | --- |
| `pre_registration` | 预登记 |
| `pre_report` | 事前报告 |
| `initial` | 初始登记 |
| `termination` | 终止登记 |

页面选择的流程、上传材料的流程和创建审核任务的流程必须一致。

### 2.2 审核模式 `review_mode`

| 值 | 执行规则 | AI兜底 |
| --- | --- | --- |
| `all` | 当前流程全部启用的脚本规则和AI规则 | 脚本无法执行时允许AI兜底；默认值 |
| `ai_only` | 仅执行规则库中 `review_method=ai` 的启用规则 | 不涉及脚本规则 |
| `script_only` | 仅执行规则库中 `review_method=script` 的启用规则 | 禁止AI兜底，无法执行的脚本记为 `error` |

创建任务时，后台会按流程和模式加载当前全部启用规则并生成不可变快照。任务创建后修改、停用或新增规则，不影响该任务；新任务会重新读取最新规则库。

### 2.3 任务状态

| 状态 | 含义 |
| --- | --- |
| `queued` | 已创建，等待执行 |
| `running` | 正在审核 |
| `done` | 审核执行完成 |
| `partial_failed` | 部分AI批次或脚本执行失败，已完成结果仍然保留 |
| `failed` | 任务整体失败 |
| `cancelled` | 用户取消 |
| `interrupted` | 服务重启导致任务中断 |

终态为：`done`、`partial_failed`、`failed`、`cancelled`、`interrupted`。

### 2.4 单规则状态

| 状态 | 含义 |
| --- | --- |
| `passed` | 规则审核通过 |
| `failed` | 有明确证据证明违反规则，会生成问题卡片 |
| `not_applicable` | 规则触发条件不成立 |
| `undetermined` | 材料或证据不足，无法完成判断 |
| `error` | 规则执行或AI批次发生错误 |

## 3. 健康检查

### 请求

```http
GET /api/rule-engine/health
```

```bash
curl -sS "http://192.168.21.103:28101/api/rule-engine/health"
```

### 响应示例

```json
{
  "status": "ok",
  "service": "trust-rule-engine",
  "ai_configured": true,
  "ai_model": "deepseek-chat"
}
```

使用 `all` 或 `ai_only` 前，应确认 `ai_configured=true`。`script_only` 不依赖大模型配置。

## 4. 上传并解析材料

### 接口

```http
POST /api/rule-engine/materials
Content-Type: multipart/form-data
```

### 表单字段

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `file` | 是 | 材料文件 |
| `process` | 是 | 登记流程 |
| `material_type` | 否 | 材料类型；不传时根据文件名判断 |

支持扩展名：`.json`、`.xlsx`、`.xlsm`、`.pdf`、`.docx`、`.txt`。

- 单文件最大100MB。
- 不支持老版本 `.doc`。
- 扫描型PDF暂不支持OCR，应上传文本型PDF。
- 同一流程不允许重复上传同名、同类型文件；需要重新上传时先删除旧材料。
- 实际登记系统导出的申请模板JSON会自动识别流程和模板版本，并转换为中文字段路径。

### cURL示例

```bash
curl -sS -X POST \
  "http://192.168.21.103:28101/api/rule-engine/materials" \
  -F "process=pre_registration" \
  -F "material_type=申报模板" \
  -F "file=@新预登记.json"
```

上传申请书PDF：

```bash
curl -sS -X POST \
  "http://192.168.21.103:28101/api/rule-engine/materials" \
  -F "process=pre_registration" \
  -F "material_type=申请书" \
  -F "file=@信托产品预登记申请书.pdf"
```

### 成功响应示例

```json
{
  "file_id": "a1b2c3d4e5f6",
  "original_name": "新预登记.json",
  "size_bytes": 5883,
  "size_human": "5.7 KB",
  "material_type": "申报模板",
  "process": "pre_registration",
  "uploaded_at": 1780000000,
  "parse_status": "已解析",
  "parse_error": null,
  "segments_count": 165,
  "file_kind": "json",
  "parser_profile": "registration_export",
  "template_version": "v2401.1",
  "request_type": "0",
  "mapping_version": "pre_registration-v1",
  "parse_warnings": []
}
```

只有 `parse_status=已解析` 的材料才能用于创建审核任务。如果返回 `解析失败`，应查看 `parse_error` 并修正材料后重新上传。

## 5. 查询和管理已上传材料

### 查询指定流程的材料

```bash
curl -sS \
  "http://192.168.21.103:28101/api/rule-engine/materials?process=pre_registration"
```

### 查询材料元数据

```bash
curl -sS \
  "http://192.168.21.103:28101/api/rule-engine/materials/a1b2c3d4e5f6"
```

### 查询解析结果

```bash
curl -sS \
  "http://192.168.21.103:28101/api/rule-engine/materials/a1b2c3d4e5f6/extracted"
```

解析结果主要结构：

```json
{
  "material_name": "新预登记.json",
  "material_type": "申报模板",
  "file_kind": "json",
  "segments": [
    {
      "location": "产品基本信息.信托产品全称",
      "text": "示例信托计划",
      "raw_location": "projectList[0].pro_pre_regi.xtcpqc",
      "raw_text": "示例信托计划"
    }
  ]
}
```

### 删除材料

```bash
curl -sS -X DELETE \
  "http://192.168.21.103:28101/api/rule-engine/materials/a1b2c3d4e5f6"
```

响应：

```json
{"deleted":"a1b2c3d4e5f6"}
```

## 6. 创建审核任务

### 接口

```http
POST /api/rule-engine/reviews
Content-Type: application/json
```

### 推荐请求：使用已上传材料ID

```bash
curl -sS -X POST \
  "http://192.168.21.103:28101/api/rule-engine/reviews" \
  -H "Content-Type: application/json" \
  -d '{
    "process": "pre_registration",
    "review_mode": "all",
    "file_ids": [
      "a1b2c3d4e5f6",
      "b2c3d4e5f6a1"
    ]
  }'
```

`file_ids`中的所有材料必须存在、解析成功且属于同一 `process`，同一个ID不能重复。

### 仅执行AI规则

```json
{
  "process": "pre_registration",
  "review_mode": "ai_only",
  "file_ids": ["a1b2c3d4e5f6"]
}
```

### 仅执行脚本规则

```json
{
  "process": "pre_registration",
  "review_mode": "script_only",
  "file_ids": ["a1b2c3d4e5f6"]
}
```

### 创建成功响应

HTTP状态码为 `202 Accepted`：

```json
{
  "task_id": "5deec96e4c704f418dca1c238f154663",
  "snapshot_id": "60e8c824177b4aa9962ff54f8428dddf",
  "review_mode": "all",
  "status": "queued",
  "rule_count": 469,
  "snapshot_sha256": "f86d..."
}
```

创建接口是异步的，返回 `202` 不代表审核已经完成。调用方必须保存 `task_id`，随后查询任务状态。

### 直接提交解析结果

如果调用方已经自行解析材料，可以不上传文件，直接提交 `materials`：

```json
{
  "process": "pre_registration",
  "review_mode": "all",
  "materials": [
    {
      "material_name": "预登记申报模板.json",
      "material_type": "申报模板",
      "file_kind": "json",
      "segments": [
        {
          "location": "产品基本信息.信托产品全称",
          "text": "示例信托计划",
          "raw_location": "",
          "raw_text": ""
        }
      ]
    }
  ]
}
```

`materials`和`file_ids`必须且只能提供一种。一般建议使用上传接口和 `file_ids`，避免调用方解析格式与规则引擎不一致。

## 7. 查询审核进度

### 接口

```http
GET /api/rule-engine/reviews/{task_id}
```

```bash
curl -sS \
  "http://192.168.21.103:28101/api/rule-engine/reviews/5deec96e4c704f418dca1c238f154663"
```

### 响应示例

```json
{
  "task_id": "5deec96e4c704f418dca1c238f154663",
  "process": "pre_registration",
  "snapshot_id": "60e8c824177b4aa9962ff54f8428dddf",
  "review_mode": "all",
  "status": "running",
  "rule_count": 469,
  "completed_rule_count": 320,
  "progress_percent": 68.23,
  "status_counts": {
    "passed": 180,
    "failed": 12,
    "not_applicable": 95,
    "undetermined": 33,
    "error": 0
  },
  "created_at": 1780000000.1,
  "started_at": 1780000000.2,
  "finished_at": null,
  "error": ""
}
```

建议每1至2秒轮询一次。当状态进入终态后停止轮询，再调用结果接口。

## 8. 获取完整审核结果

### 接口

```http
GET /api/rule-engine/reviews/{task_id}/result
```

```bash
curl -sS \
  "http://192.168.21.103:28101/api/rule-engine/reviews/5deec96e4c704f418dca1c238f154663/result"
```

### 顶层结构

```json
{
  "task_id": "5deec96e4c704f418dca1c238f154663",
  "snapshot_id": "60e8c824177b4aa9962ff54f8428dddf",
  "review_mode": "all",
  "status": "done",
  "summary": {},
  "issues": [],
  "rule_results": [],
  "batch_logs": [],
  "failed_rule_ids": []
}
```

### `summary` 汇总

```json
{
  "process": "pre_registration",
  "conclusion": "发现审核问题",
  "total_rules": 469,
  "passed_count": 250,
  "failed_count": 20,
  "not_applicable_count": 110,
  "undetermined_count": 89,
  "error_count": 0,
  "issue_count": 16,
  "high_risk_count": 2,
  "medium_risk_count": 10,
  "low_risk_count": 4
}
```

`conclusion`可能为：

- `未发现问题`：没有失败问题，且审核完整完成。
- `发现审核问题`：至少有一条失败规则生成问题卡片。
- `审核未完整完成`：存在 `undetermined`、`error`，或任务为部分失败/失败/中断。

### `issues` 问题卡片

只有 `failed` 规则会生成问题卡片。相同事实可能合并为一张卡片，并在 `rule_ids` 中保留关联规则。

```json
{
  "issue_id": "ISSUE-0001",
  "rule_id": "PRE_REG-AI-0021",
  "review_dimension": "文本语义合规",
  "issue_summary": "委托人及财产来源披露不完整",
  "risk_level": "中风险",
  "rule_basis": {
    "basis_type": "规则库规则",
    "basis_file": "附件1《预登记要素表及填表说明》",
    "rule_text": "委托人及财产来源应完整披露。"
  },
  "issue_location": [
    {
      "material_name": "新预登记.json",
      "location": "交易结构.委托人及财产来源",
      "value": "补充-委托人及财产来源"
    }
  ],
  "suggestion": "请补充委托人全称、主体类型、证件号码及资金来源。",
  "execution_method": "ai",
  "rule_ids": ["PRE_REG-AI-0021"],
  "rule_dimensions": ["文本语义合规"],
  "rule_bases": []
}
```

业务系统如果只展示问题，应主要读取 `issues`。

使用 `jq` 只输出问题卡片：

```bash
curl -fsS \
  "http://192.168.21.103:28101/api/rule-engine/reviews/${TASK_ID}/result" \
  | jq '.issues'
```

该命令是在客户端从完整响应中提取 `issues`。当前服务器仍返回完整审核结果，暂未提供独立的“仅返回 issues”接口。调用方即使只展示问题卡片，也应同时检查 `summary.conclusion`、`summary.undetermined_count` 和 `summary.error_count`，避免遗漏“审核未完整完成”的情况。

### `rule_results` 全部逐规则结果

```json
{
  "rule_id": "PRE_REG-AI-0021",
  "status": "failed",
  "execution_method": "ai",
  "summary": "委托人及财产来源披露不完整",
  "suggestion": "请补充委托人全称、主体类型、证件号码及资金来源。",
  "evidence": [
    {
      "material_name": "新预登记.json",
      "location": "交易结构.委托人及财产来源",
      "value": "补充-委托人及财产来源"
    }
  ],
  "error": "",
  "batch_id": "AI-0001",
  "duration_seconds": 3.2
}
```

`execution_method`可能为：

- `script`：脚本执行器完成。
- `ai`：原生AI规则。
- `ai_fallback`：脚本规则无法执行后由AI兜底；只会出现在 `all` 模式。

`batch_logs`用于排查AI批次、token、耗时和失败原因；`failed_rule_ids`列出批次失败或规则执行错误的规则ID。

## 9. SSE实时事件（可选）

```http
GET /api/rule-engine/reviews/{task_id}/events
Accept: text/event-stream
```

```bash
curl -N \
  "http://192.168.21.103:28101/api/rule-engine/reviews/5deec96e4c704f418dca1c238f154663/events"
```

事件包括：`task_created`、`task_started`、`script_completed`、`batch_update`、`task_finished`、`task_failed`、`task_cancelled`、`task_retry`。

断线重连时可通过请求头 `Last-Event-ID` 继续读取后续事件。

## 10. 取消与重试

### 取消任务

```bash
curl -sS -X POST \
  "http://192.168.21.103:28101/api/rule-engine/reviews/5deec96e4c704f418dca1c238f154663/cancel"
```

只有未进入终态的任务可以取消。

### 重试失败规则

```bash
curl -sS -X POST \
  "http://192.168.21.103:28101/api/rule-engine/reviews/5deec96e4c704f418dca1c238f154663/retry-failed"
```

只允许重试 `partial_failed`、`failed`、`interrupted` 状态的任务。重试继续使用原任务的材料、规则快照和 `review_mode`，不会读取最新规则库。

## 11. Python完整调用示例

安装依赖：

```bash
pip install requests
```

示例代码：

```python
from pathlib import Path
import time

import requests


BASE_URL = "http://192.168.21.103:28101"
PROCESS = "pre_registration"
REVIEW_MODE = "all"
TERMINAL_STATUSES = {"done", "partial_failed", "failed", "cancelled", "interrupted"}


def upload_material(path: str, material_type: str | None = None) -> str:
    file_path = Path(path)
    data = {"process": PROCESS}
    if material_type:
        data["material_type"] = material_type
    with file_path.open("rb") as file_handle:
        response = requests.post(
            f"{BASE_URL}/api/rule-engine/materials",
            data=data,
            files={"file": (file_path.name, file_handle)},
            timeout=180,
        )
    response.raise_for_status()
    metadata = response.json()
    if metadata["parse_status"] != "已解析":
        raise RuntimeError(
            f"材料解析失败：{metadata.get('parse_error') or metadata['parse_status']}"
        )
    return metadata["file_id"]


def create_review(file_ids: list[str]) -> str:
    response = requests.post(
        f"{BASE_URL}/api/rule-engine/reviews",
        json={
            "process": PROCESS,
            "review_mode": REVIEW_MODE,
            "file_ids": file_ids,
        },
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    print("任务已创建：", payload)
    return payload["task_id"]


def wait_for_review(task_id: str) -> dict:
    while True:
        response = requests.get(
            f"{BASE_URL}/api/rule-engine/reviews/{task_id}",
            timeout=30,
        )
        response.raise_for_status()
        status = response.json()
        print(
            f"状态={status['status']}，进度={status['progress_percent']}%，"
            f"完成规则={status['completed_rule_count']}/{status['rule_count']}"
        )
        if status["status"] in TERMINAL_STATUSES:
            return status
        time.sleep(2)


def get_result(task_id: str) -> dict:
    response = requests.get(
        f"{BASE_URL}/api/rule-engine/reviews/{task_id}/result",
        timeout=60,
    )
    response.raise_for_status()
    return response.json()


file_ids = [
    upload_material("新预登记.json", "申报模板"),
    upload_material("信托产品预登记申请书.pdf", "申请书"),
]
task_id = create_review(file_ids)
final_status = wait_for_review(task_id)
result = get_result(task_id)

print("任务终态：", final_status["status"])
print("审核结论：", result["summary"]["conclusion"])
print("问题数量：", result["summary"]["issue_count"])
for issue in result["issues"]:
    print(issue["issue_id"], issue["risk_level"], issue["issue_summary"])
```

## 12. 常见错误

| HTTP状态码 | 常见原因 | 处理方式 |
| --- | --- | --- |
| `400` | 文件为空、扩展名不支持、材料ID格式错误 | 检查请求参数和文件 |
| `404` | 材料ID或任务ID不存在 | 检查保存的ID是否正确 |
| `409` | 重复上传、材料未解析成功、流程不一致、当前模式无启用规则、任务状态不允许取消或重试 | 查看响应中的 `detail` |
| `413` | 文件超过100MB | 压缩、拆分或调整服务端限制 |
| `422` | `process`/`review_mode`非法，`materials`与`file_ids`同时为空或同时提供，ID重复 | 按接口模型修正JSON |
| `500` | 服务端存储、快照或执行异常 | 记录 `task_id`、响应内容和服务器日志 |

FastAPI错误响应通常为：

```json
{
  "detail": "具体错误原因"
}
```

调用方必须对HTTP状态码调用 `raise_for_status()` 或实现等效检查，不能仅根据响应体判断成功。

## 13. 联调检查清单

- 健康检查返回 `status=ok`。
- AI模式下 `ai_configured=true`。
- 上传响应中 `parse_status=已解析`。
- 所有 `file_id` 属于同一登记流程。
- 创建任务成功保存 `task_id` 和 `snapshot_id`。
- 轮询直到任务进入终态。
- 使用 `summary.conclusion` 展示整体结论。
- 使用 `issues` 展示问题卡片。
- 使用 `rule_results` 做逐规则追溯。
- 对 `undetermined`、`error`、`partial_failed` 提示审核未完整完成。
