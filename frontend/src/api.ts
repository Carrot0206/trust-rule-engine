import axios from 'axios'
import type {
  RuleLibraryImportPreview,
  RuleLibraryProcess,
  RuleLibraryResponse,
  RuleLibraryRule,
  RuleLibraryRuleInput,
  ExtractedMaterial,
  ReviewTaskStatus,
  ReviewUpload,
  RuleEngineReviewResult,
  RuleEngineReviewMode,
  RuleEngineReviewStatus,
  ReviewCase,
  IssueDisposition,
  ManualIssue,
  ReviewComments,
  StoredReport,
  ReviewActivity,
  ReportCenterItem,
  ReportDetail,
  ReportVersion,
  MetricDefinition,
  MetricFilterOptions,
  MetricOverview,
  MetricTrends,
  ReportMetricResponse,
  RuleMetricResponse,
  ReportTemplateDefinition,
  ReportTemplateDetail,
  ReportTemplateListItem,
  ReportTemplateValidation,
  ReportTemplateVersion,
  ReportVariableDefinition,
} from './types'


const http = axios.create({ baseURL: '/api', timeout: 60_000 })

function reviewerHeaders() {
  const reviewer = sessionStorage.getItem('trust-reviewer-name')?.trim() || ''
  return { 'X-Reviewer-Name': encodeURIComponent(reviewer) }
}

export async function getRuleLibraryRules(process: RuleLibraryProcess): Promise<RuleLibraryResponse> {
  const { data } = await http.get('/rule-library/rules', { params: { process } })
  return data
}

export async function createRuleLibraryRule(payload: RuleLibraryRuleInput): Promise<RuleLibraryRule> {
  const { data } = await http.post('/rule-library/rules', payload)
  return data
}

export async function updateRuleLibraryRule(ruleId: string, payload: RuleLibraryRuleInput): Promise<RuleLibraryRule> {
  const { data } = await http.put(`/rule-library/rules/${ruleId}`, payload)
  return data
}

export async function copyRuleLibraryRule(ruleId: string): Promise<RuleLibraryRule> {
  const { data } = await http.post(`/rule-library/rules/${ruleId}/copy`)
  return data
}

export async function setRuleLibraryRuleEnabled(ruleId: string, enabled: boolean): Promise<RuleLibraryRule> {
  const { data } = await http.patch(`/rule-library/rules/${ruleId}/enabled`, { enabled })
  return data
}

export async function deleteRuleLibraryRule(ruleId: string) {
  const { data } = await http.delete(`/rule-library/rules/${ruleId}`)
  return data
}

export async function deleteRuleLibraryRules(ruleIds: string[]) {
  const { data } = await http.post('/rule-library/rules/batch-delete', { rule_ids: ruleIds })
  return data as { deleted_count: number; requested_count: number }
}

export async function deleteRuleLibraryRulesByProcess(process: RuleLibraryProcess) {
  const { data } = await http.delete('/rule-library/rules/by-process', { params: { process } })
  return data as { process: RuleLibraryProcess; deleted_count: number }
}

export async function previewRuleLibraryImport(process: RuleLibraryProcess, file: File): Promise<RuleLibraryImportPreview> {
  const form = new FormData()
  form.append('file', file)
  const { data } = await http.post('/rule-library/import/preview', form, {
    params: { process },
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data
}

export async function commitRuleLibraryImport(
  process: RuleLibraryProcess,
  file: File,
): Promise<{ imported_count: number; script_count: number; ai_count: number }> {
  const form = new FormData()
  form.append('file', file)
  const { data } = await http.post('/rule-library/import/commit', form, {
    params: { process },
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data
}

export async function downloadRuleLibraryTemplate(process: RuleLibraryProcess) {
  const { data } = await http.get('/rule-library/template', { params: { process }, responseType: 'blob' })
  const url = URL.createObjectURL(data)
  const link = document.createElement('a')
  link.href = url
  link.download = `${process}_rule_library_template.xlsx`
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

export async function listReviewUploads(process: RuleLibraryProcess): Promise<ReviewUpload[]> {
  const { data } = await http.get('/rule-engine/materials', { params: { process } })
  return data
}

export async function uploadReviewFile(
  process: RuleLibraryProcess,
  file: File,
): Promise<ReviewUpload> {
  const form = new FormData()
  form.append('file', file)
  form.append('process', process)
  const { data } = await http.post('/rule-engine/materials', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data
}

export async function deleteReviewUpload(fileId: string) {
  const { data } = await http.delete(`/rule-engine/materials/${fileId}`)
  return data
}

export async function getReviewUploadExtracted(fileId: string): Promise<ExtractedMaterial> {
  const { data } = await http.get(`/rule-engine/materials/${fileId}/extracted`)
  return data
}

export async function createRuleEngineReview(
  process: RuleLibraryProcess,
  fileIds: string[],
  reviewMode: RuleEngineReviewMode = 'all',
  caseId?: string,
  caseMetadata?: Record<string, string>,
): Promise<{
  task_id: string
  case_id: string
  snapshot_id: string
  review_mode: RuleEngineReviewMode
  status: ReviewTaskStatus
  rule_count: number
}> {
  const { data } = await http.post('/rule-engine/reviews', {
    process,
    review_mode: reviewMode,
    file_ids: fileIds,
    case_id: caseId,
    case_metadata: caseMetadata || {},
  })
  return data
}

export async function listReviewCases(params: Record<string, unknown>) {
  const { data } = await http.get('/rule-engine/cases', { params })
  return data as { items: ReviewCase[]; total: number; page: number; page_size: number }
}

export async function getReviewCase(caseId: string): Promise<ReviewCase> {
  const { data } = await http.get(`/rule-engine/cases/${caseId}`)
  return data
}

export async function updateReviewCase(caseId: string, changes: Partial<ReviewCase>) {
  const { data } = await http.patch(`/rule-engine/cases/${caseId}`, changes, { headers: reviewerHeaders() })
  return data as ReviewCase
}

export async function deleteReviewCase(caseId: string) {
  const { data } = await http.delete(`/rule-engine/cases/${caseId}`, { headers: reviewerHeaders() })
  return data as { deleted_count: number; requested_count: number }
}

export async function deleteReviewCases(caseIds: string[]) {
  const { data } = await http.post(
    '/rule-engine/cases/batch-delete',
    { case_ids: caseIds },
    { headers: reviewerHeaders() },
  )
  return data as { deleted_count: number; requested_count: number }
}

export async function getRunReviewData(caseId: string, taskId: string) {
  const { data } = await http.get(`/rule-engine/cases/${caseId}/runs/${taskId}/dispositions`)
  return data as {
    dispositions: IssueDisposition[]
    manual_issues: ManualIssue[]
    comments: ReviewComments
  }
}

export async function saveIssueDisposition(
  caseId: string,
  taskId: string,
  issueId: string,
  status: IssueDisposition['status'],
  comment: string,
  expectedVersion: number,
) {
  const { data } = await http.put(
    `/rule-engine/cases/${caseId}/runs/${taskId}/issues/${issueId}/disposition`,
    { status, comment, expected_version: expectedVersion },
    { headers: reviewerHeaders() },
  )
  return data as IssueDisposition
}

export async function createManualIssue(caseId: string, taskId: string, payload: Partial<ManualIssue>) {
  const { data } = await http.post(
    `/rule-engine/cases/${caseId}/runs/${taskId}/manual-issues`,
    payload,
    { headers: reviewerHeaders() },
  )
  return data as ManualIssue
}

export async function updateManualIssue(
  caseId: string,
  taskId: string,
  manualIssueId: string,
  payload: Partial<ManualIssue>,
) {
  const { data } = await http.put(
    `/rule-engine/cases/${caseId}/runs/${taskId}/manual-issues/${manualIssueId}`,
    payload,
    { headers: reviewerHeaders() },
  )
  return data as ManualIssue
}

export async function deleteManualIssue(caseId: string, taskId: string, manualIssueId: string) {
  await http.delete(
    `/rule-engine/cases/${caseId}/runs/${taskId}/manual-issues/${manualIssueId}`,
    { headers: reviewerHeaders() },
  )
}

export async function saveReviewComments(
  caseId: string,
  taskId: string,
  payload: Pick<ReviewComments, 'standard_comment' | 'custom_comment' | 'incomplete_acknowledgement'>,
) {
  const { data } = await http.put(
    `/rule-engine/cases/${caseId}/runs/${taskId}/comments`,
    payload,
    { headers: reviewerHeaders() },
  )
  return data as ReviewComments
}

export async function completeCaseReview(caseId: string, taskId: string) {
  const { data } = await http.post(
    `/rule-engine/cases/${caseId}/runs/${taskId}/complete`,
    {},
    { headers: reviewerHeaders() },
  )
  return data as StoredReport
}

export async function getReportPreview(caseId: string, taskId: string) {
  const { data } = await http.get(`/rule-engine/cases/${caseId}/runs/${taskId}/report/preview`)
  return data
}

export async function getReviewActivity(caseId: string, taskId: string) {
  const { data } = await http.get(`/rule-engine/cases/${caseId}/runs/${taskId}/activity`)
  return data as ReviewActivity[]
}

export async function listCaseReports(caseId: string) {
  const { data } = await http.get(`/rule-engine/cases/${caseId}/reports`)
  return data as StoredReport[]
}

export function reportPdfUrl(caseId: string, reportId: string) {
  return `/api/rule-engine/cases/${caseId}/reports/${reportId}/pdf`
}

export async function listReportCenter(params: Record<string, unknown>) {
  const { data } = await http.get('/rule-engine/reports', { params })
  return data as { items: ReportCenterItem[]; total: number; page: number; page_size: number }
}

export async function getReportCenterDetail(reportId: string) {
  const { data } = await http.get(`/rule-engine/reports/${reportId}`)
  return data as ReportDetail
}

export async function generateDraftReport(caseId: string, taskId?: string, templateVersionId?: string) {
  const { data } = await http.post(
    '/rule-engine/reports/generate',
    { case_id: caseId, task_id: taskId, template_version_id: templateVersionId },
    { headers: reviewerHeaders() },
  )
  return data as { report_id: string; report_version_id: string; job_id: string }
}

export async function listReportTemplates(params: Record<string, unknown> = {}) {
  const { data } = await http.get('/rule-engine/report-templates', { params })
  return data as { items: ReportTemplateListItem[]; total: number; page: number; page_size: number }
}

export async function getReportTemplate(templateId: string) {
  const { data } = await http.get(`/rule-engine/report-templates/${templateId}`)
  return data as ReportTemplateDetail
}

export async function createReportTemplate(payload: { template_code: string; name: string; process: string }) {
  const { data } = await http.post('/rule-engine/report-templates', payload, { headers: reviewerHeaders() })
  return data as ReportTemplateDetail
}

export async function updateReportTemplate(templateId: string, payload: { template_code?: string; name?: string }) {
  const { data } = await http.patch(`/rule-engine/report-templates/${templateId}`, payload, { headers: reviewerHeaders() })
  return data as ReportTemplateDetail
}

export async function createReportTemplateDraft(templateId: string, sourceVersionId: string) {
  const { data } = await http.post(`/rule-engine/report-templates/${templateId}/versions`, { source_version_id: sourceVersionId }, { headers: reviewerHeaders() })
  return data as ReportTemplateVersion
}

export async function saveReportTemplateDraft(templateId: string, versionId: string, definition: ReportTemplateDefinition, expectedVersion: number) {
  const { data } = await http.put(`/rule-engine/report-templates/${templateId}/versions/${versionId}`, { definition, expected_version: expectedVersion }, { headers: reviewerHeaders() })
  return data as ReportTemplateVersion
}

export async function deleteReportTemplateDraft(templateId: string, versionId: string) {
  await http.delete(`/rule-engine/report-templates/${templateId}/versions/${versionId}`, { headers: reviewerHeaders() })
}

export async function validateReportTemplate(templateId: string, versionId: string, definition: ReportTemplateDefinition) {
  const { data } = await http.post(`/rule-engine/report-templates/${templateId}/versions/${versionId}/validate`, { definition })
  return data as ReportTemplateValidation
}

export async function previewReportTemplate(templateId: string, versionId: string, caseId: string, definition: ReportTemplateDefinition) {
  const { data } = await http.post(`/rule-engine/report-templates/${templateId}/versions/${versionId}/preview`, { case_id: caseId, definition })
  return data as { html: string; sections: Array<Record<string, unknown>>; validation: ReportTemplateValidation }
}

export async function publishReportTemplate(templateId: string, versionId: string) {
  const { data } = await http.post(`/rule-engine/report-templates/${templateId}/versions/${versionId}/publish`, {}, { headers: reviewerHeaders() })
  return data as ReportTemplateVersion
}

export async function archiveReportTemplate(templateId: string) {
  const { data } = await http.post(`/rule-engine/report-templates/${templateId}/archive`, {}, { headers: reviewerHeaders() })
  return data as ReportTemplateDetail
}

export async function getReportTemplateVariables(process?: string) {
  const { data } = await http.get('/rule-engine/report-templates/variables', { params: { process } })
  return data as { schema_version: string; variables: ReportVariableDefinition[]; metrics: ReportVariableDefinition[] }
}

export async function regenerateReport(reportId: string, versionId: string) {
  const { data } = await http.post(
    `/rule-engine/reports/${reportId}/versions/${versionId}/regenerate`,
    {},
    { headers: reviewerHeaders() },
  )
  return data as { report_id: string; report_version_id: string; job_id: string }
}

export async function publishReportVersion(reportId: string, versionId: string) {
  const { data } = await http.post(
    `/rule-engine/reports/${reportId}/versions/${versionId}/publish`,
    {},
    { headers: reviewerHeaders() },
  )
  return data as ReportVersion
}

export async function voidReportVersion(reportId: string, versionId: string, reason: string) {
  const { data } = await http.post(
    `/rule-engine/reports/${reportId}/versions/${versionId}/void`,
    { reason },
    { headers: reviewerHeaders() },
  )
  return data as ReportVersion
}

export async function deleteDraftReport(reportId: string, versionId: string) {
  await http.delete(`/rule-engine/reports/${reportId}/versions/${versionId}`, { headers: reviewerHeaders() })
}

export function reportCenterHtmlUrl(reportId: string, versionId: string) {
  return `/api/rule-engine/reports/${reportId}/versions/${versionId}/html`
}

export function reportCenterPdfUrl(reportId: string, versionId: string) {
  return `/api/rule-engine/reports/${reportId}/versions/${versionId}/pdf`
}

export async function getMetricDefinitions(params: Record<string, unknown> = {}) {
  const { data } = await http.get('/rule-engine/metrics/definitions', { params })
  return data as { generated_at: number; items: MetricDefinition[]; total: number }
}

export async function getMetricOverview(params: Record<string, unknown>) {
  const { data } = await http.get('/rule-engine/metrics/overview', { params })
  return data as MetricOverview
}

export async function getMetricTrends(params: Record<string, unknown>) {
  const { data } = await http.get('/rule-engine/metrics/trends', { params })
  return data as MetricTrends
}

export async function getRuleMetrics(params: Record<string, unknown>) {
  const { data } = await http.get('/rule-engine/metrics/rules', { params })
  return data as RuleMetricResponse
}

export async function getReportMetrics(params: Record<string, unknown>) {
  const { data } = await http.get('/rule-engine/metrics/reports', { params })
  return data as ReportMetricResponse
}

export async function getMetricFilterOptions() {
  const { data } = await http.get('/rule-engine/metrics/filters')
  return data as MetricFilterOptions
}

export async function getRuleEngineHealth(): Promise<{
  status: string
  service: string
  ai_configured: boolean
  ai_model: string
}> {
  const { data } = await http.get('/rule-engine/health')
  return data
}

export async function getRuleEngineReview(taskId: string): Promise<RuleEngineReviewStatus> {
  const { data } = await http.get(`/rule-engine/reviews/${taskId}`)
  return data
}

export async function getRuleEngineReviewResult(taskId: string): Promise<RuleEngineReviewResult> {
  const { data } = await http.get(`/rule-engine/reviews/${taskId}/result`)
  return data
}

export async function cancelRuleEngineReview(taskId: string) {
  const { data } = await http.post(`/rule-engine/reviews/${taskId}/cancel`)
  return data as { task_id: string; status: ReviewTaskStatus }
}

export async function retryRuleEngineReview(taskId: string) {
  const { data } = await http.post(`/rule-engine/reviews/${taskId}/retry-failed`)
  return data as { task_id: string; status: ReviewTaskStatus; retry_rule_ids: string[] }
}

const REVIEW_EVENT_TYPES = [
  'task_started',
  'script_completed',
  'batch_update',
  'task_finished',
  'task_failed',
  'task_cancelled',
  'task_retry',
] as const

export function subscribeRuleEngineEvents(
  taskId: string,
  onEvent: (eventType: string, payload: Record<string, unknown>) => void,
  onConnectionError?: () => void,
) {
  const source = new EventSource(`/api/rule-engine/reviews/${taskId}/events`)
  for (const eventType of REVIEW_EVENT_TYPES) {
    source.addEventListener(eventType, (event) => {
      try {
        const payload = JSON.parse((event as MessageEvent).data)
        onEvent(eventType, payload)
      } catch {
        onEvent(eventType, {})
      }
    })
  }
  source.onerror = () => onConnectionError?.()
  return () => source.close()
}
