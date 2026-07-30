export type RiskLevel = '高风险' | '中风险' | '低风险'

export type RuleLibraryProcess =
  | 'pre_registration'
  | 'pre_report'
  | 'initial'
  | 'termination'

export type RuleLibraryMethod = 'script' | 'ai'
export type RuleLibraryObject = '文件' | '材料' | '表' | '字段' | '跨材料'
export type RuleLibraryDimension =
  | '文件格式标准化'
  | '法定要素完整性'
  | '文本语义合规'
  | '跨文件数据一致性'
  | '非标资产穿透'
  | '报送时效合规'

export interface RuleLibraryRuleInput {
  rule_id: string
  rule_name: string
  process: RuleLibraryProcess
  review_method: RuleLibraryMethod
  applicable_materials: string[]
  rule_object: RuleLibraryObject
  table_name: string
  field_path: string
  review_dimension: RuleLibraryDimension
  trigger_condition: string
  rule_text: string
  basis_text: string
  risk_level: RiskLevel
  version: string
  enabled: boolean
  remarks: string
  operator: string
  script_params: Record<string, unknown>
  special_prompt: string
}

export interface RuleLibraryRule extends RuleLibraryRuleInput {
  source_file: string
  source_sheet: string
  source_row: number
  created_at: number
  updated_at: number
  visual_rule: string
}

export interface RuleLibraryResponse {
  process: RuleLibraryProcess
  total: number
  script_count: number
  ai_count: number
  enabled_count: number
  rules: RuleLibraryRule[]
}

export interface RuleLibraryImportIssue {
  sheet: string
  row: number
  rule_id: string
  message: string
}

export interface RuleLibraryImportPreview {
  filename: string
  process: RuleLibraryProcess
  total_rules: number
  script_count: number
  ai_count: number
  valid: boolean
  errors: RuleLibraryImportIssue[]
  preview: RuleLibraryRule[]
}

export type ReviewTaskStatus =
  | 'queued'
  | 'running'
  | 'done'
  | 'partial_failed'
  | 'failed'
  | 'cancelled'
  | 'interrupted'

export type RuleExecutionStatus =
  | 'passed'
  | 'failed'
  | 'not_applicable'
  | 'undetermined'
  | 'error'

export type RuleExecutionMethod = 'script' | 'ai' | 'ai_fallback'

export interface ReviewUpload {
  file_id: string
  original_name: string
  size_bytes: number
  material_type?: string | null
  process?: RuleLibraryProcess | null
  uploaded_at: number
  parse_status?: string
  parse_error?: string | null
  parser_profile?: string
  template_version?: string
  request_type?: string
  mapping_version?: string
  parse_warnings?: string[]
}

export interface MaterialSegment {
  location: string
  text: string
  raw_location?: string
  raw_text?: string
}

export interface ExtractedMaterial {
  material_name: string
  material_type: string
  file_kind: 'json' | 'pdf' | 'docx' | 'txt' | 'excel' | 'unknown'
  size_bytes?: number | null
  segments: MaterialSegment[]
  parser_profile?: string
  template_version?: string
  request_type?: string
  mapping_version?: string
  parse_warnings?: string[]
}

export interface RuleEvidence {
  material_name: string
  location: string
  value: string
}

export interface FormulaComparison {
  expression: string
  computed_value: string
  expected_field: string
  expected_value: string
  difference: string
  relation: string
  tolerance: string
  operands: RuleEvidence[]
}

export interface RuleBasis {
  basis_type: string
  basis_file: string
  rule_text: string
}

export interface ReviewIssue {
  issue_id: string
  rule_id: string
  review_dimension: string
  issue_summary: string
  risk_level: RiskLevel
  rule_basis: RuleBasis
  issue_location: RuleEvidence[]
  formula_comparison?: FormulaComparison | null
  suggestion: string
  execution_method: RuleExecutionMethod
  rule_ids: string[]
  rule_dimensions: string[]
  rule_bases: RuleBasis[]
}

export interface RuleExecutionResult {
  rule_id: string
  status: RuleExecutionStatus
  execution_method: RuleExecutionMethod
  summary: string
  suggestion: string
  evidence: RuleEvidence[]
  formula_comparison?: FormulaComparison | null
  error: string
  batch_id: string
  duration_seconds: number
}

export interface RuleEngineBatchLog {
  batch_id: string
  execution_method: 'ai' | 'ai_fallback'
  review_dimension: string
  rule_ids: string[]
  status: 'running' | 'success' | 'failed' | 'cancelled'
  duration_seconds: number
  input_tokens: number
  output_tokens: number
  materials_used: string[]
  error: string
  attempts: number
}

export interface RuleEngineSummary {
  process: RuleLibraryProcess
  conclusion: '未发现问题' | '发现审核问题' | '审核未完整完成'
  total_rules: number
  passed_count: number
  failed_count: number
  not_applicable_count: number
  undetermined_count: number
  error_count: number
  issue_count: number
  high_risk_count: number
  medium_risk_count: number
  low_risk_count: number
}

export interface RuleEngineReviewResult {
  task_id: string
  snapshot_id: string
  review_mode: RuleEngineReviewMode
  status: ReviewTaskStatus
  summary: RuleEngineSummary
  issues: ReviewIssue[]
  rule_results: RuleExecutionResult[]
  batch_logs: RuleEngineBatchLog[]
  failed_rule_ids: string[]
}

export interface RuleEngineReviewStatus {
  task_id: string
  process: RuleLibraryProcess
  snapshot_id: string
  review_mode: RuleEngineReviewMode
  status: ReviewTaskStatus
  rule_count: number
  completed_rule_count: number
  progress_percent: number
  status_counts: Record<RuleExecutionStatus, number>
  created_at: number
  started_at: number | null
  finished_at: number | null
  error: string
}

export type RuleEngineReviewMode = 'all' | 'ai_only' | 'script_only'

export type CaseWorkflowStatus = 'ai_reviewing' | 'pending_review' | 'execution_abnormal' | 'completed'
export type DispositionStatus = 'adopted' | 'ignored' | 'false_positive'

export interface ReviewCase {
  case_id: string
  process: RuleLibraryProcess
  latest_task_id: string
  product_code: string
  product_name: string
  institution_code: string
  institution_name: string
  submission_no: string
  workflow_status: CaseWorkflowStatus
  overall_risk: string
  issue_count: number
  disposed_count: number
  reviewer: string
  metadata: Record<string, unknown>
  created_at: number
  updated_at: number
  task_created_at?: number | null
  ai_review_duration_seconds?: number | null
  review_started_at?: number | null
  closed_at: number | null
  execution_status: ReviewTaskStatus
  started_at?: number | null
  finished_at?: number | null
  error?: string
  run_count?: number
  report_count?: number
  rule_count?: number
  completed_rule_count?: number
  runs?: CaseRun[]
  reports?: StoredReport[]
  report_state?: CaseReportState | null
  latest_materials?: ExtractedMaterial[]
}

export interface CaseRun {
  case_id: string
  task_id: string
  run_no: number
  status: ReviewTaskStatus
  snapshot_id: string
  created_at: number
  task_created_at: number
  ai_review_duration_seconds?: number | null
  started_at: number | null
  finished_at: number | null
  error: string
  report_id?: string | null
  report_version?: number | null
  generated_at?: number | null
}

export interface IssueDisposition {
  disposition_id: string
  task_id: string
  issue_id: string
  status: DispositionStatus
  comment: string
  reviewer: string
  version: number
  created_at: number
  updated_at: number
}

export interface ManualIssue {
  manual_issue_id: string
  task_id: string
  risk_level: RiskLevel
  review_dimension: string
  summary: string
  evidence: RuleEvidence[]
  basis_text: string
  suggestion: string
  creator: string
  created_at: number
  updated_at: number
}

export interface ReviewComments {
  task_id: string
  standard_comment: string
  custom_comment: string
  incomplete_acknowledgement: string
  reviewer: string
  updated_at: number
}

export interface ReviewReportPayload {
  report_id?: string
  report_version?: number
  generated_by?: string
  generated_at?: number
  case: Pick<ReviewCase, 'case_id' | 'process' | 'product_code' | 'product_name' | 'institution_code' | 'institution_name' | 'submission_no' | 'created_at'>
  run: {
    task_id: string
    status: ReviewTaskStatus
    snapshot_id: string
    snapshot_sha256: string
    review_mode: RuleEngineReviewMode
    started_at: number | null
    finished_at: number | null
    total_rules: number
  }
  conclusion: string
  overall_risk: string
  statistics: Record<string, number>
  issues: Array<Record<string, unknown>>
  incomplete_results: RuleExecutionResult[]
  comments: ReviewComments
}

export interface StoredReport {
  report_id: string
  case_id: string
  task_id: string
  report_version: number
  report: ReviewReportPayload
  generated_by: string
  generated_at: number
}

export interface CaseReportState {
  report_id: string
  report_version_id: string
  task_id: string
  version_no: number | null
  status: ReportVersionStatus
  generation_method: string
  job_id: string | null
  job_status: ReportJobStatus | null
  error: string
}

export type ReportVersionStatus = 'draft' | 'published' | 'superseded' | 'voided'
export type ReportJobStatus = 'pending' | 'running' | 'succeeded' | 'failed'

export interface ReportCenterItem {
  report_id: string
  case_id: string
  process: RuleLibraryProcess
  product_name: string
  product_code: string
  institution_name: string
  reviewer: string
  report_version_id: string
  task_id: string
  version_no: number | null
  status: ReportVersionStatus
  generation_method: string
  version_created_at: number
  published_at: number | null
  job_id: string | null
  job_status: ReportJobStatus | null
  updated_at: number
  template_id?: string | null
  template_version_id?: string | null
  template_name?: string | null
  template_version_no?: number | null
}

export interface ReportVersion {
  report_version_id: string
  report_id: string
  snapshot_id: string
  task_id: string
  version_no: number | null
  status: ReportVersionStatus
  deterministic_report: ReviewReportPayload
  ai_analysis: Record<string, unknown>
  final_report: ReviewReportPayload
  template_version: string
  prompt_version: string
  model_name: string
  generation_method: string
  created_by: string
  created_at: number
  published_at: number | null
  superseded_at: number | null
  voided_at: number | null
  void_reason: string
  job_id: string | null
  job_status: ReportJobStatus | null
  job_error: string
  auto_publish: boolean
  attempt_count: number
  template_id?: string | null
  template_version_id?: string | null
  template_name?: string | null
  template_version_no?: number | null
  render_context_id?: string | null
  context_sha256?: string | null
}

export interface ReportDetail {
  report_id: string
  case_id: string
  process: RuleLibraryProcess
  product_name: string
  product_code: string
  institution_name: string
  submission_no: string
  reviewer: string
  current_published_version_id: string | null
  created_at: number
  updated_at: number
  versions: ReportVersion[]
}

export type ReportTemplateSectionType = 'title' | 'fact_table' | 'metric_grid' | 'text' | 'ai_narrative' | 'issue_list' | 'incomplete_list' | 'comments'
export type ReportTemplateVersionStatus = 'draft' | 'published' | 'superseded'

export interface ReportTemplateSection {
  section_id: string
  title: string
  type: ReportTemplateSectionType
  enabled: boolean
  show_when: 'always' | 'non_empty' | 'has_items'
  config: Record<string, any>
}

export interface ReportTemplateDefinition {
  schema_version: 'ReportTemplateSchemaV1'
  name: string
  sections: ReportTemplateSection[]
}

export interface ReportTemplateVersion {
  template_version_id: string
  template_id: string
  version_no: number | null
  status: ReportTemplateVersionStatus
  schema_version: string
  definition: ReportTemplateDefinition
  lock_version: number
  created_by: string
  created_at: number
  published_at: number | null
  superseded_at: number | null
  is_default: boolean
}

export interface ReportTemplateListItem {
  template_id: string
  template_code: string
  name: string
  report_type: 'single_case_review'
  process: RuleLibraryProcess
  status: 'active' | 'archived'
  created_by: string
  created_at: number
  updated_at: number
  archived_at: number | null
  current_version: number | null
  draft_version_id: string | null
  is_default: boolean
}

export interface ReportTemplateDetail extends ReportTemplateListItem {
  versions: ReportTemplateVersion[]
}

export interface ReportVariableDefinition {
  code: string
  name: string
  category: string
  value_type: string
  required?: boolean
  metric_code?: string
  unit?: string
  formula?: string
  version?: string
}

export interface ReportTemplateValidation {
  valid: boolean
  errors: Array<{ path: string; message: string }>
}

export interface ReviewActivity {
  activity_type: 'disposition' | 'manual_issue' | 'comments' | 'report'
  activity_at: number
  operator?: string
  creator?: string
  generated_by?: string
  action?: string
  issue_id?: string
  summary?: string
  report_version?: number
}

export interface MetricDefinition {
  code: string
  name: string
  topic: string
  description: string
  formula: string
  unit: string
  time_field: string
  dimensions: string[]
  version: string
}

export interface MetricValue {
  code: string
  name: string
  value: number | null
  unit: string
  numerator: number | null
  denominator: number | null
  sample_count: number | null
  definition_version: string
}

export interface MetricEnvelope {
  period: { date_from: string; date_to: string; timezone: string }
  filters: Record<string, string>
  generated_at: number
}

export interface MetricOverview extends MetricEnvelope {
  metrics: MetricValue[]
}

export interface MetricTrendPoint {
  period_start: string
  period_end: string
  value: number | null
  numerator: number | null
  denominator: number | null
  sample_count: number | null
}

export interface MetricTrendSeries {
  code: string
  name: string
  unit: string
  points: MetricTrendPoint[]
}

export interface MetricTrends extends MetricEnvelope {
  granularity: 'day' | 'week' | 'month'
  series: MetricTrendSeries[]
}

export interface RuleMetricItem {
  rule_id: string
  rule_name: string
  execution_methods: RuleExecutionMethod[]
  metrics: Record<string, number | null>
  samples: { executions: number; conclusive: number; disposed_issues: number }
}

export interface RuleMetricResponse extends MetricEnvelope {
  items: RuleMetricItem[]
  total: number
  page: number
  page_size: number
  sort_by: string
  sort_order: 'asc' | 'desc'
}

export interface ReportMetricResponse extends MetricEnvelope {
  metrics: MetricValue[]
  trend: Array<{
    date: string
    generated: number
    succeeded: number
    fallback: number
    preview: number
    download: number
  }>
}

export interface MetricFilterOptions {
  generated_at: number
  processes: RuleLibraryProcess[]
  institutions: string[]
  reviewers: string[]
  rule_ids: string[]
}
