import { useEffect, useMemo, useState } from 'react'
import {
  Alert,
  Button,
  Descriptions,
  Drawer,
  Form,
  Input,
  List,
  Modal,
  Popconfirm,
  Progress,
  Select,
  Space,
  Tag,
  Timeline,
  message,
} from 'antd'
import {
  AuditOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  FileAddOutlined,
  FileDoneOutlined,
  FileSyncOutlined,
  HistoryOutlined,
} from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  completeCaseReview,
  createManualIssue,
  deleteManualIssue,
  getReportPreview,
  getReportTemplate,
  generateDraftReport,
  getReviewActivity,
  reportPdfUrl,
  saveReviewComments,
  listReportTemplates,
  updateManualIssue,
  updateReviewCase,
} from '../../api'
import { PROCESS_LABELS } from '../rule-library/config'
import type {
  ManualIssue,
  ReviewActivity,
  ReviewCase,
  ReviewComments,
  ReviewReportPayload,
  ReviewTaskStatus,
  StoredReport,
} from '../../types'


interface Props {
  caseInfo: ReviewCase
  taskId: string
  taskStatus: ReviewTaskStatus
  issueCount: number
  disposedCount: number
  incompleteCount: number
  manualIssues: ManualIssue[]
  comments: ReviewComments
  onRefresh: () => Promise<void>
  onCaseUpdated: (caseInfo: ReviewCase) => void
}

interface ManualIssueForm {
  risk_level: ManualIssue['risk_level']
  review_dimension: string
  summary: string
  material_name?: string
  location?: string
  value?: string
  basis_text?: string
  suggestion?: string
}

const DISPOSITION_LABELS: Record<string, string> = {
  adopted: '采纳',
  ignored: '忽略',
  false_positive: '误报',
}

function formatTime(value?: number | null) {
  return value ? dayjs.unix(value).format('YYYY-MM-DD HH:mm:ss') : '-'
}

function activityText(item: ReviewActivity) {
  if (item.activity_type === 'report') return `生成正式报告 V${item.report_version || '-'}`
  if (item.activity_type === 'comments') return '更新审查意见'
  if (item.activity_type === 'manual_issue') return `维护人工问题：${item.summary || '-'}`
  return `${item.action === 'created' ? '新增' : '修改'}问题处置 ${item.issue_id || ''}`
}

export default function HumanReviewPanel({
  caseInfo,
  taskId,
  taskStatus,
  issueCount,
  disposedCount,
  incompleteCount,
  manualIssues,
  comments,
  onRefresh,
  onCaseUpdated,
}: Props) {
  const [standardComment, setStandardComment] = useState('')
  const [customComment, setCustomComment] = useState('')
  const [incompleteAcknowledgement, setIncompleteAcknowledgement] = useState('')
  const [savingComments, setSavingComments] = useState(false)
  const [manualOpen, setManualOpen] = useState(false)
  const [editingManual, setEditingManual] = useState<ManualIssue | null>(null)
  const [manualForm] = Form.useForm<ManualIssueForm>()
  const [preview, setPreview] = useState<ReviewReportPayload | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [activityOpen, setActivityOpen] = useState(false)
  const [activities, setActivities] = useState<ReviewActivity[]>([])
  const [caseModalOpen, setCaseModalOpen] = useState(false)
  const [caseForm] = Form.useForm()
  const [historyOpen, setHistoryOpen] = useState(false)
  const [experimentOpen, setExperimentOpen] = useState(false)
  const [experimentTemplateId, setExperimentTemplateId] = useState('')
  const [experimentTemplates, setExperimentTemplates] = useState<Array<{ value: string; label: string }>>([])
  const [experimentLoading, setExperimentLoading] = useState(false)
  const report = caseInfo.reports?.find((item) => item.task_id === taskId)
  const reportState = caseInfo.report_state?.task_id === taskId ? caseInfo.report_state : null
  const readOnly = Boolean(report) || (caseInfo.workflow_status === 'completed' && caseInfo.latest_task_id === taskId)

  useEffect(() => {
    setStandardComment(comments.standard_comment || '')
    setCustomComment(comments.custom_comment || '')
    setIncompleteAcknowledgement(comments.incomplete_acknowledgement || '')
  }, [comments])

  useEffect(() => {
    if (!reportState || !['pending', 'running'].includes(reportState.job_status || '')) return
    const timer = window.setInterval(onRefresh, 2000)
    return () => window.clearInterval(timer)
  }, [onRefresh, reportState])

  const blockers = useMemo(() => {
    const items: string[] = []
    if (!['done', 'partial_failed'].includes(taskStatus)) items.push('规则执行未正常结束，需先重试或发起新运行')
    if (disposedCount < issueCount) items.push(`仍有 ${issueCount - disposedCount} 条 AI 问题未处置`)
    return items
  }, [disposedCount, issueCount, taskStatus])

  async function persistComments(showSuccess = true) {
    setSavingComments(true)
    try {
      await saveReviewComments(caseInfo.case_id, taskId, {
        standard_comment: standardComment,
        custom_comment: customComment,
        incomplete_acknowledgement: incompleteAcknowledgement,
      })
      if (showSuccess) message.success('审查意见已保存')
      await onRefresh()
    } catch (error: any) {
      message.error(error?.response?.data?.detail || '审查意见保存失败')
      throw error
    } finally {
      setSavingComments(false)
    }
  }

  function openManual(issue?: ManualIssue) {
    setEditingManual(issue || null)
    manualForm.setFieldsValue(issue ? {
      risk_level: issue.risk_level,
      review_dimension: issue.review_dimension,
      summary: issue.summary,
      material_name: issue.evidence[0]?.material_name,
      location: issue.evidence[0]?.location,
      value: issue.evidence[0]?.value,
      basis_text: issue.basis_text,
      suggestion: issue.suggestion,
    } : { risk_level: '中风险' })
    setManualOpen(true)
  }

  async function submitManual() {
    const values = await manualForm.validateFields()
    const evidence = values.material_name || values.location || values.value
      ? [{ material_name: values.material_name || '', location: values.location || '', value: values.value || '' }]
      : []
    const payload = { ...values, evidence }
    try {
      if (editingManual) {
        await updateManualIssue(caseInfo.case_id, taskId, editingManual.manual_issue_id, payload)
      } else {
        await createManualIssue(caseInfo.case_id, taskId, payload)
      }
      message.success(editingManual ? '人工问题已更新' : '人工问题已新增')
      setManualOpen(false)
      manualForm.resetFields()
      await onRefresh()
    } catch (error: any) {
      message.error(error?.response?.data?.detail || '人工问题保存失败')
    }
  }

  async function openPreview() {
    setPreviewLoading(true)
    try {
      setPreview(await getReportPreview(caseInfo.case_id, taskId))
    } catch (error: any) {
      message.error(error?.response?.data?.detail || '报告预览生成失败')
    } finally {
      setPreviewLoading(false)
    }
  }

  async function complete() {
    try {
      await persistComments(false)
      const created = await completeCaseReview(caseInfo.case_id, taskId)
      message.success(created.report_version ? `审查已完成，正式报告 V${created.report_version} 已生成` : '审查已完成，报告正在生成')
      await onRefresh()
    } catch (error: any) {
      if (!error?.response) return
      message.error(error.response.data?.detail || '完成审查失败')
    }
  }

  async function showActivity() {
    setActivityOpen(true)
    try {
      setActivities(await getReviewActivity(caseInfo.case_id, taskId))
    } catch (error: any) {
      message.error(error?.response?.data?.detail || '活动记录加载失败')
    }
  }

  async function experimentReport() {
    setExperimentLoading(true)
    try {
      const created = await generateDraftReport(caseInfo.case_id, taskId, experimentTemplateId || undefined)
      message.success('AI 报告试生成任务已创建')
      setExperimentOpen(false)
      window.open(`/review-center/reports/${created.report_id}`, '_blank', 'noopener,noreferrer')
    } catch (error: any) {
      message.error(error?.response?.data?.detail || 'AI 报告试生成失败')
    } finally { setExperimentLoading(false) }
  }

  async function openExperiment() {
    try {
      const templates = await listReportTemplates({ process: caseInfo.process, status: 'active', page_size: 100 })
      const details = await Promise.all(templates.items.map((item) => getReportTemplate(item.template_id)))
      const options = details.flatMap((template) => template.versions
        .filter((version) => ['draft', 'published', 'superseded'].includes(version.status))
        .map((version) => ({
          value: version.template_version_id,
          label: `${template.name} · ${version.status === 'draft' ? '草稿' : version.status === 'published' ? '已发布' : '历史版本'}${version.version_no ? ` V${version.version_no}` : ''}${version.is_default ? ' · 默认' : ''}`,
        })))
      setExperimentTemplates(options)
      setExperimentTemplateId(options.find((item) => item.label.includes('· 默认'))?.value || '')
      setExperimentOpen(true)
    } catch (error: any) { message.error(error?.response?.data?.detail || '报告模板加载失败') }
  }

  async function saveCaseMetadata() {
    const values = await caseForm.validateFields()
    try {
      const updated = await updateReviewCase(caseInfo.case_id, values)
      onCaseUpdated(updated)
      setCaseModalOpen(false)
      message.success('案件信息已更新')
    } catch (error: any) {
      message.error(error?.response?.data?.detail || '案件信息更新失败')
    }
  }

  return (
    <section className="human-review-panel">
      <div className="human-review-heading">
        <div>
          <h3><AuditOutlined /> 人工审查</h3>
          <span>AI 问题处置 {disposedCount}/{issueCount}</span>
        </div>
        <Progress type="circle" size={42} percent={issueCount ? Math.round(disposedCount * 100 / issueCount) : 100} />
      </div>

      <Descriptions size="small" column={1} className="case-summary" items={[
        { key: 'case', label: '案件编号', children: caseInfo.case_id },
        { key: 'product', label: '产品', children: `${caseInfo.product_name || '-'}（${caseInfo.product_code || '-'}）` },
        { key: 'institution', label: '机构', children: caseInfo.institution_name || '-' },
      ]} />
      <Space wrap className="human-review-tools">
        <Button size="small" icon={<EditOutlined />} onClick={() => {
          caseForm.setFieldsValue(caseInfo)
          setCaseModalOpen(true)
        }}>案件信息</Button>
        <Button size="small" icon={<HistoryOutlined />} onClick={() => setHistoryOpen(true)}>运行历史</Button>
        <Button size="small" icon={<HistoryOutlined />} onClick={showActivity}>活动留痕</Button>
      </Space>

      <div className="human-review-subsection">
        <div className="human-review-subhead">
          <strong>人工新增问题</strong>
          {!readOnly && <Button size="small" type="link" icon={<FileAddOutlined />} onClick={() => openManual()}>新增</Button>}
        </div>
        {manualIssues.length === 0 ? <div className="human-review-empty">暂无人工新增问题</div> : (
          <List size="small" dataSource={manualIssues} renderItem={(item) => (
            <List.Item actions={readOnly ? [] : [
              <Button key="edit" type="text" size="small" icon={<EditOutlined />} onClick={() => openManual(item)} />,
              <Popconfirm key="delete" title="删除该人工问题？" onConfirm={async () => {
                await deleteManualIssue(caseInfo.case_id, taskId, item.manual_issue_id)
                await onRefresh()
              }}><Button type="text" danger size="small" icon={<DeleteOutlined />} /></Popconfirm>,
            ]}>
              <List.Item.Meta title={<><Tag color={item.risk_level === '高风险' ? 'error' : item.risk_level === '中风险' ? 'warning' : 'success'}>{item.risk_level}</Tag>{item.summary}</>} description={item.review_dimension} />
            </List.Item>
          )} />
        )}
      </div>

      <div className="human-review-subsection">
        <strong>审查意见</strong>
        <Input.TextArea disabled={readOnly} value={standardComment} onChange={(event) => setStandardComment(event.target.value)} placeholder="标准化意见" autoSize={{ minRows: 2, maxRows: 5 }} />
        <Input.TextArea disabled={readOnly} value={customComment} onChange={(event) => setCustomComment(event.target.value)} placeholder="自主意见" autoSize={{ minRows: 2, maxRows: 5 }} />
        {incompleteCount > 0 && (
          <Input.TextArea disabled={readOnly} value={incompleteAcknowledgement} onChange={(event) => setIncompleteAcknowledgement(event.target.value)} placeholder="未完整判断人工说明（可选）" autoSize={{ minRows: 2, maxRows: 5 }} />
        )}
        {!readOnly && <Button block loading={savingComments} onClick={() => persistComments()}>保存意见</Button>}
      </div>

      {!readOnly && blockers.length > 0 && <Alert type="warning" showIcon message="暂不能完成审查" description={blockers.join('；')} />}
      {readOnly && !report && reportState && <Alert
        type={reportState.job_status === 'failed' ? 'error' : 'info'}
        showIcon
        message={reportState.job_status === 'failed' ? '报告生成失败，可前往报告中心重新生成' : '案件已完成，正式报告正在生成'}
        action={<Button size="small" href={`/rule-library/reports/${reportState.report_id}`}>报告中心</Button>}
      />}
      <Space wrap className="human-review-final-actions">
        <Button loading={previewLoading} onClick={openPreview}>实时报告预览</Button>
        {!readOnly && <Button icon={<FileSyncOutlined />} onClick={openExperiment}>AI 报告试生成</Button>}
        {readOnly ? (
          report ? <Button type="primary" icon={<DownloadOutlined />} href={reportPdfUrl(caseInfo.case_id, report.report_id)}>下载正式 PDF</Button> : null
        ) : (
          <Button type="primary" icon={<FileDoneOutlined />} disabled={blockers.length > 0} onClick={complete}>完成审查</Button>
        )}
      </Space>

      <Modal open={manualOpen} title={editingManual ? '编辑人工问题' : '新增人工问题'} okText="保存" onOk={submitManual} onCancel={() => setManualOpen(false)} destroyOnHidden>
        <Form form={manualForm} layout="vertical">
          <Space.Compact block>
            <Form.Item name="risk_level" label="风险等级" rules={[{ required: true }]} style={{ width: '40%' }}><Select options={['高风险', '中风险', '低风险'].map((value) => ({ value, label: value }))} /></Form.Item>
            <Form.Item name="review_dimension" label="审查维度" rules={[{ required: true }]} style={{ width: '60%' }}><Input /></Form.Item>
          </Space.Compact>
          <Form.Item name="summary" label="问题描述" rules={[{ required: true }]}><Input.TextArea rows={3} /></Form.Item>
          <Form.Item name="material_name" label="证据材料"><Input /></Form.Item>
          <Form.Item name="location" label="证据位置"><Input /></Form.Item>
          <Form.Item name="value" label="证据值"><Input /></Form.Item>
          <Form.Item name="basis_text" label="规则依据"><Input.TextArea rows={2} /></Form.Item>
          <Form.Item name="suggestion" label="整改建议"><Input.TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>

      <Modal open={experimentOpen} title="AI 报告试生成" okText="开始生成" confirmLoading={experimentLoading} onOk={experimentReport} onCancel={() => setExperimentOpen(false)}>
        <Form layout="vertical"><Form.Item label="报告模板"><Select showSearch optionFilterProp="label" allowClear placeholder="默认发布模板" value={experimentTemplateId || undefined} options={experimentTemplates} onChange={(value) => setExperimentTemplateId(value || '')} /></Form.Item></Form>
        <Alert type="info" showIcon message="草稿和历史模板仅用于试生成，不会改变当前流程的正式默认模板。" />
      </Modal>

      <Modal open={Boolean(preview)} title="审核报告实时预览（非正式）" width={760} footer={<Button onClick={() => setPreview(null)}>关闭</Button>} onCancel={() => setPreview(null)}>
        {preview && <div className="report-preview">
          <Alert type="info" showIcon message="该预览会随处置与意见变化；仅完成审查后生成的正式报告不可变。" />
          <Descriptions bordered size="small" column={2} items={[
            { key: 'case', label: '案件编号', children: preview.case.case_id },
            { key: 'process', label: '登记流程', children: PROCESS_LABELS[preview.case.process] },
            { key: 'product', label: '产品名称', children: preview.case.product_name || '-' },
            { key: 'institution', label: '申报机构', children: preview.case.institution_name || '-' },
            { key: 'risk', label: '总体风险', children: preview.overall_risk },
            { key: 'conclusion', label: '总体结论', children: preview.conclusion },
          ]} />
          <List header={`问题清单（${preview.issues.length}）`} dataSource={preview.issues} renderItem={(item: any) => <List.Item><List.Item.Meta title={<><Tag>{item.risk_level}</Tag>{item.issue_summary || item.summary}</>} description={`${item.review_dimension || '-'} · ${DISPOSITION_LABELS[item.disposition?.status] || '待处置'} · ${item.disposition?.comment || '无意见'}`} /></List.Item>} />
        </div>}
      </Modal>

      <Drawer open={activityOpen} title="活动时间线" width={460} onClose={() => setActivityOpen(false)}>
        <Timeline items={activities.map((item) => ({ children: <><strong>{activityText(item)}</strong><div>{item.operator || item.creator || item.generated_by || '-'}</div><small>{formatTime(item.activity_at)}</small></> }))} />
        {activities.length === 0 && <div className="human-review-empty">暂无活动记录</div>}
      </Drawer>

      <Modal open={caseModalOpen} title="编辑案件信息" okText="保存" onOk={saveCaseMetadata} onCancel={() => setCaseModalOpen(false)}>
        <Form form={caseForm} layout="vertical">
          <Form.Item name="product_name" label="产品名称"><Input /></Form.Item>
          <Form.Item name="product_code" label="产品编号"><Input /></Form.Item>
          <Form.Item name="institution_name" label="申报机构"><Input /></Form.Item>
          <Form.Item name="institution_code" label="机构编号"><Input /></Form.Item>
          <Form.Item name="submission_no" label="申请编号"><Input /></Form.Item>
        </Form>
      </Modal>

      <Modal open={historyOpen} title="案件运行与报告历史" width={720} footer={<Button onClick={() => setHistoryOpen(false)}>关闭</Button>} onCancel={() => setHistoryOpen(false)}>
        <List dataSource={caseInfo.runs || []} renderItem={(run) => {
          const runReport = caseInfo.reports?.find((item: StoredReport) => item.task_id === run.task_id)
          return <List.Item actions={runReport ? [<Button key="pdf" type="link" href={reportPdfUrl(caseInfo.case_id, runReport.report_id)}>PDF</Button>] : []}>
            <List.Item.Meta title={`第 ${run.run_no} 次运行 · ${run.status}`} description={`任务 ${run.task_id} · ${formatTime(run.created_at)}${runReport ? ` · 正式报告 V${runReport.report_version}` : ''}`} />
          </List.Item>
        }} />
      </Modal>
    </section>
  )
}
