# 信托登记规则库与规则引擎

本项目已从 `trust-ai-review-demo` 中独立出来，提供规则库前端、材料上传解析、规则库API，以及独立的异步规则引擎API。

供其他系统联调使用的完整说明见 [`docs/规则引擎API调用说明.md`](docs/规则引擎API调用说明.md)。

## 目录

```text
trust-rule-engine/
├── backend/
│   ├── api/            # 规则库及规则引擎API
│   ├── services/       # 规则库、任务编排、提示词和AI客户端
│   ├── executors/      # 十九类脚本operator和AI批次执行器
│   ├── models/         # 任务、快照和结果模型
│   ├── storage/        # SQLite任务持久化
│   ├── data/           # 当前规则库JSON
│   └── tests/
├── frontend/           # 独立规则库页面
├── deploy/             # Nginx与systemd配置参考
└── docs/
```

## 本地启动

```bash
cd trust-rule-engine
python3 -m venv backend/.venv
source backend/.venv/bin/activate
pip install -r backend/requirements.txt
cd frontend && npm install && cd ..
./start.sh
```

- 规则库页面：`http://127.0.0.1:5174/rule-library/`
- 审核任务中心：`http://127.0.0.1:5174/rule-library/tasks`
- 报告中心：`http://127.0.0.1:5174/review-center/reports`
- 指标中心：`http://127.0.0.1:5174/review-center/metrics`
- 报告模板管理：`http://127.0.0.1:5174/review-center/templates`
- 信托产品登记审核：`http://127.0.0.1:5174/rule-library/review`
- 后端文档：`http://127.0.0.1:8001/docs`
- 健康检查：`http://127.0.0.1:8001/api/rule-engine/health`

## 一键部署

```bash
cd "/Users/xieyinghan/Downloads/ai审核信托产品登记demo/trust-rule-engine"
./deploy/upload_and_update.sh root@192.168.21.103
```

该命令同时支持首次安装和日常更新，默认保留服务器规则库、任务数据库、上传材料和模型密钥。需要用本地规则库覆盖服务器规则库时追加 `--sync-rules`。详细说明见 `deploy/README.md`。

## 数据

规则库默认读取 `backend/data/rule_library/rules.json`，任务默认写入 `backend/data/rule_engine.db`，上传材料默认保存在 `backend/data/materials`。生产环境分别通过 `RULE_LIBRARY_FILE`、`RULE_ENGINE_DB_FILE` 和 `MATERIAL_UPLOAD_DIR` 指向独立持久化目录，升级程序时不要覆盖该目录。

新审核页面的上传、解析和审核接口均由规则引擎后端 `127.0.0.1:8001` 提供，本地不需要启动原审核后端 `8000`。支持 JSON、XLSX/XLSM、文本型PDF、DOCX和TXT；扫描型PDF第一版不支持OCR。

实际登记系统导出的JSON支持预登记、事前报告、初始登记和终止登记。解析器会识别BOM及32位报文头，根据 `requestType` 校验登记流程，把接口字段代码和枚举代码转换为规则库使用的中文路径和值，并保留 `raw_location`、`raw_text` 供追溯。普通测试JSON仍沿用递归扁平化解析。

四流程运行时映射位于 `backend/data/template_mappings`，生产环境不需要部署XLSM。登记模板更新后，在项目总目录执行：

```bash
python3 tools/generate_registration_template_mappings.py
python3 tools/generate_registration_template_mappings.py --check
```

未知模板版本在字段结构和枚举代码仍可完整识别时兼容解析并返回警告；未知表、字段、枚举代码、流程不一致或多产品JSON会解析失败。

复制 `backend/.env.example` 为 `backend/.env` 并填写 DeepSeek 配置。该配置由规则引擎独立维护，不再读取原审核Demo的环境变量。AI完整输入输出默认保留7天，可通过 `AI_TRACE_RETENTION_DAYS` 调整。为保证 `AI_MAX_CONCURRENCY=2500` 是服务级全局限制，第一版必须使用单个 Uvicorn worker。

## 审核API

创建任务时按审核模式加载指定流程的启用规则并固化快照。`review_mode` 支持：

- `all`：脚本规则和AI规则，脚本无法执行时允许AI兜底；默认值。
- `ai_only`：只执行规则库中的原生AI规则。
- `script_only`：只执行脚本规则，脚本无法执行时记录错误，不调用AI兜底。

```bash
curl -X POST http://127.0.0.1:8001/api/rule-engine/materials \
  -F process=pre_registration \
  -F file=@预登记申报模板.xlsx
```

新审核页面使用上传接口返回的 `file_id` 创建任务：

```bash
curl -X POST http://127.0.0.1:8001/api/rule-engine/reviews \
  -H 'Content-Type: application/json' \
  -d '{"process":"pre_registration","review_mode":"ai_only","file_ids":["替换为材料ID"]}'
```

原有直接提交解析结果的接口仍保持兼容：

```bash
curl -X POST http://127.0.0.1:8001/api/rule-engine/reviews \
  -H 'Content-Type: application/json' \
  -d '{
    "process": "pre_registration",
    "review_mode": "script_only",
    "materials": [{
      "material_name": "预登记申报模板.json",
      "material_type": "申报模板",
      "file_kind": "json",
      "segments": [{"location": "产品基本信息.产品名称", "text": "示例信托计划"}]
    }]
  }'
```

返回的 `task_id` 可用于以下接口：

- `GET /api/rule-engine/reviews/{task_id}`：状态与进度
- `GET /api/rule-engine/reviews/{task_id}/result`：汇总、问题卡片、逐规则结果和批次日志
- `GET /api/rule-engine/reviews/{task_id}/events`：SSE进度事件
- `POST /api/rule-engine/reviews/{task_id}/cancel`：取消未结束任务
- `POST /api/rule-engine/reviews/{task_id}/retry-failed`：使用原快照重试失败批次

创建任务时同时返回 `case_id`。案件负责串联同一业务的历次规则运行、人工处置和正式报告：

- `GET /api/rule-engine/cases`：分页查询任务中心，支持流程、执行/业务状态、风险、审查员、日期和关键词筛选
- `GET /api/rule-engine/cases/{case_id}`：恢复案件最新运行、材料快照、运行历史和报告历史
- `DELETE /api/rule-engine/cases/{case_id}`、`POST /api/rule-engine/cases/batch-delete`：删除案件及其运行、处置、报告和规则快照；运行中案件拒绝删除
- `PUT .../issues/{issue_id}/disposition`：持久化采纳、忽略或误报结论，使用版本号防止覆盖他人修改
- `POST/PUT/DELETE .../manual-issues`：维护人工新增问题
- `PUT .../comments`：保存标准化意见、自主意见和未完整判断确认说明
- `POST .../complete`：在同一事务中校验处置、固化正式报告数据快照、完成案件并创建持久化生成任务
- `GET /api/rule-engine/cases/{case_id}/reports/{report_id}/pdf`：从正式报告快照按需生成中文 PDF

## 报告中心

报告中心将报告数据、报告版本和生成任务分开持久化：

- `report_data_snapshots`：`CaseReportSnapshotV1` 统一事实数据，正式快照按运行唯一且不可修改。
- `reports` / `report_versions`：管理逻辑报告与 `draft`、`published`、`superseded`、`voided` 业务版本。草稿不占用正式版本号。
- `report_templates` / `report_template_versions` / `report_template_defaults`：管理结构化报告模板、不可变发布版本和各流程默认模板。
- `report_render_contexts`：冻结模板变量与单案件指标解析结果，防止后续模板或指标口径变化影响历史报告。
- `report_generation_jobs`：独立管理 `pending`、`running`、`succeeded`、`failed` 生成状态，服务重启会恢复未完成任务。
- DeepSeek 只生成执行摘要、关键风险分析、未完整判断分析和整改建议；指标、风险统计和人工结论均来自冻结快照。
- DeepSeek 未配置、超时、输出非法或引用不存在的问题 ID 时，自动使用确定性回退，不阻断案件完成。
- `report_analysis_v2` 将审核问题和未完整判断规则分为两个 ID 命名空间；引用校验失败时携带合法 ID 白名单纠错重试一次，每次原始响应和校验错误均保留 7 天。

主要接口：

- `GET /api/rule-engine/reports`：分页检索单案件报告
- `POST /api/rule-engine/reports/generate`：审查完成前创建 AI 试生成草稿
- `GET /api/rule-engine/reports/{report_id}`：报告与全部版本详情
- `GET/POST /api/rule-engine/report-templates`：分页查询或新建结构化报告模板
- `GET /api/rule-engine/report-templates/variables`：查询可绑定的案件字段、问题集合、AI分析字段和单案件指标
- `PUT /api/rule-engine/report-templates/{template_id}/versions/{version_id}`：使用乐观锁保存模板草稿
- `POST /api/rule-engine/report-templates/{template_id}/versions/{version_id}/publish`：发布模板并设为对应流程默认版本
- `POST .../regenerate`、`POST .../publish`、`POST .../void`：重新生成、发布与作废
- `GET .../html`、`GET .../pdf`：HTML 预览与正式 PDF

写接口需提供 URL 编码后的 `X-Reviewer-Name` 请求头。首版仅用于操作留痕，不作为身份认证或权限控制。

流程值为 `pre_registration`、`pre_report`、`initial`、`termination`。未传 `review_mode` 时保持原有 `all` 行为。审核模式会写入规则快照，重试任务继续使用原模式。服务重启时未结束任务会转为 `interrupted`，可通过重试接口继续。

## 验证

```bash
python3 -m unittest discover backend/tests
python3 -m compileall -q backend
python3 ../tools/generate_registration_template_mappings.py --check
cd frontend
npm run lint
npm run build
```

外部继续使用 `28101` 端口时，可直接使用 `deploy/nginx.trust-platform.conf` 同时路由原审核Demo和本项目；详细步骤见 `deploy/README.md`。
