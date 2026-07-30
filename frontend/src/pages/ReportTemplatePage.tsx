import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Empty, Form, Input, Modal, Pagination, Popconfirm, Select,
  Space, Switch, Table, Tag, Tooltip, message,
} from 'antd'
import {
  ArrowDownOutlined, ArrowLeftOutlined, ArrowUpOutlined, CheckCircleOutlined,
  CopyOutlined, DeleteOutlined, FileAddOutlined, PlusOutlined, ReloadOutlined,
  InfoCircleOutlined, SaveOutlined, StopOutlined, UploadOutlined,
} from '@ant-design/icons'
import dayjs from 'dayjs'
import ReviewerIdentityModal from '../components/ReviewerIdentityModal'
import { PROCESS_LABELS, PROCESS_OPTIONS } from '../components/rule-library/config'
import {
  archiveReportTemplate, createReportTemplate, createReportTemplateDraft,
  deleteReportTemplateDraft, getReportTemplate, getReportTemplateVariables,
  listReportTemplates, previewReportTemplate, publishReportTemplate,
  saveReportTemplateDraft, validateReportTemplate,
} from '../api'
import type {
  ReportTemplateDefinition, ReportTemplateDetail, ReportTemplateListItem,
  ReportTemplateSection, ReportTemplateSectionType, ReportTemplateValidation,
  ReportVariableDefinition, RuleLibraryProcess,
} from '../types'
import './reportTemplate.css'


const TYPE_LABELS: Record<ReportTemplateSectionType, string> = {
  title: '报告标题', fact_table: '事实表格', metric_grid: '指标卡片', text: '固定文本',
  ai_narrative: 'AI分析', issue_list: '问题清单', incomplete_list: '未完整判断', comments: '审查意见',
}
const SECTION_TYPE_OPTIONS = (Object.entries(TYPE_LABELS) as Array<[ReportTemplateSectionType, string]>).map(([value, label]) => ({
  value,
  label: value === 'ai_narrative' ? `${label}（大模型生成）` : label,
}))
const CONDITION_LABELS = { always: '始终显示', non_empty: '内容非空', has_items: '存在条目' }
const VERSION_LABELS = { draft: '草稿', published: '已发布', superseded: '已替代' }

function sectionTypeLabel(type: ReportTemplateSectionType) {
  return type === 'ai_narrative' ? 'AI分析 · 大模型生成' : TYPE_LABELS[type]
}

function go(path: string) {
  window.history.pushState({}, '', path)
  window.dispatchEvent(new PopStateEvent('popstate'))
}

function templateIdFromPath() {
  const match = window.location.pathname.match(/\/templates\/([^/]+)/)
  return match ? decodeURIComponent(match[1]) : ''
}

function requestedVersionId() {
  return new URLSearchParams(window.location.search).get('version') || ''
}

function cloneDefinition(value: ReportTemplateDefinition): ReportTemplateDefinition {
  return JSON.parse(JSON.stringify(value))
}

function defaultConfig(type: ReportTemplateSectionType): Record<string, unknown> {
  if (type === 'title') return { title: '信托产品登记审核报告', subtitle: '{{case.process_name}} · {{case.product_name}}' }
  if (type === 'fact_table') return { fields: [{ label: '产品名称', variable: 'case.product_name', required: true }] }
  if (type === 'metric_grid') return { metrics: ['review.ai_issue_count', 'review.confirmed_issue_count'] }
  if (type === 'text') return { content: '' }
  if (type === 'ai_narrative') return { variable: 'ai_analysis.executive_summary' }
  if (type === 'issue_list') return { collection: 'issues.confirmed', show_details: true }
  if (type === 'incomplete_list') return { collection: 'issues.incomplete' }
  return { fields: ['comments.standard_comment', 'comments.custom_comment', 'comments.incomplete_acknowledgement'] }
}

export default function ReportTemplatePage() {
  const [templateId, setTemplateId] = useState(templateIdFromPath)
  useEffect(() => {
    const handle = () => setTemplateId(templateIdFromPath())
    window.addEventListener('popstate', handle)
    return () => window.removeEventListener('popstate', handle)
  }, [])
  return templateId ? <TemplateEditor templateId={templateId} /> : <TemplateList />
}

function TemplateList() {
  const [items, setItems] = useState<ReportTemplateListItem[]>([])
  const [loading, setLoading] = useState(false)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [total, setTotal] = useState(0)
  const [process, setProcess] = useState('')
  const [keyword, setKeyword] = useState('')
  const [createOpen, setCreateOpen] = useState(false)
  const [form] = Form.useForm()
  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await listReportTemplates({ page, page_size: pageSize, process: process || undefined, keyword: keyword || undefined })
      setItems(data.items); setTotal(data.total)
    } catch (error: any) { message.error(error?.response?.data?.detail || '模板列表加载失败') }
    finally { setLoading(false) }
  }, [keyword, page, pageSize, process])
  useEffect(() => { load() }, [load])
  async function create() {
    const values = await form.validateFields()
    try {
      const item = await createReportTemplate(values)
      setCreateOpen(false); form.resetFields(); go(`/review-center/templates/${item.template_id}`)
    } catch (error: any) { message.error(error?.response?.data?.detail || '模板创建失败') }
  }
  const columns = [
    { title: '模板', key: 'name', render: (_: unknown, item: ReportTemplateListItem) => <button className="template-link" onClick={() => go(`/review-center/templates/${item.template_id}`)}><strong>{item.name}</strong><span>{item.template_code}</span></button> },
    { title: '登记流程', dataIndex: 'process', render: (value: RuleLibraryProcess) => PROCESS_LABELS[value] },
    { title: '默认模板', dataIndex: 'is_default', render: (value: boolean) => value ? <Tag color="success">当前默认</Tag> : '-' },
    { title: '发布版本', dataIndex: 'current_version', render: (value: number | null) => value ? `V${value}` : '未发布' },
    { title: '编辑状态', key: 'draft', render: (_: unknown, item: ReportTemplateListItem) => item.draft_version_id ? <Tag>有草稿</Tag> : '无草稿' },
    { title: '状态', dataIndex: 'status', render: (value: string) => <Tag color={value === 'active' ? 'processing' : 'default'}>{value === 'active' ? '启用' : '已归档'}</Tag> },
    { title: '更新时间', dataIndex: 'updated_at', render: (value: number) => dayjs.unix(value).format('YYYY-MM-DD HH:mm') },
    { title: '操作', key: 'action', render: (_: unknown, item: ReportTemplateListItem) => <Button type="link" onClick={() => go(`/review-center/templates/${item.template_id}`)}>编辑</Button> },
  ]
  return <div className="template-page"><ReviewerIdentityModal />
    <header className="template-page-header"><div><h1>报告模板管理</h1><p>按登记流程维护结构化章节、变量绑定和默认发布版本</p></div><Space><Button onClick={() => go('/review-center/reports')}>报告管理</Button><Button icon={<ReloadOutlined />} onClick={load}>刷新</Button><Button type="primary" icon={<FileAddOutlined />} onClick={() => setCreateOpen(true)}>新建模板</Button></Space></header>
    <section className="template-filters"><Select allowClear placeholder="登记流程" value={process || undefined} options={PROCESS_OPTIONS} onChange={(value) => { setProcess(value || ''); setPage(1) }} /><Input.Search allowClear placeholder="搜索模板名称或编码" value={keyword} onChange={(event) => setKeyword(event.target.value)} onSearch={() => { setPage(1); load() }} /></section>
    <section className="template-table"><Table rowKey="template_id" loading={loading} columns={columns} dataSource={items} pagination={false} scroll={{ x: 980 }} locale={{ emptyText: '暂无报告模板' }} /><Pagination current={page} pageSize={pageSize} total={total} showSizeChanger showTotal={(value) => `共 ${value} 个模板`} onChange={(next, size) => { setPage(next); setPageSize(size) }} /></section>
    <Modal title="新建报告模板" open={createOpen} okText="创建草稿" onOk={create} onCancel={() => setCreateOpen(false)} destroyOnHidden>
      <Form form={form} layout="vertical"><Form.Item name="template_code" label="模板编码" rules={[{ required: true, message: '请输入模板编码' }]}><Input placeholder="例如 TERMINATION-REVIEW" /></Form.Item><Form.Item name="name" label="模板名称" rules={[{ required: true, message: '请输入模板名称' }]}><Input placeholder="例如 终止登记审核报告" /></Form.Item><Form.Item name="process" label="登记流程" rules={[{ required: true, message: '请选择登记流程' }]}><Select options={PROCESS_OPTIONS} /></Form.Item></Form>
    </Modal>
  </div>
}

function TemplateEditor({ templateId }: { templateId: string }) {
  const [detail, setDetail] = useState<ReportTemplateDetail | null>(null)
  const [selectedVersionId, setSelectedVersionId] = useState('')
  const [definition, setDefinition] = useState<ReportTemplateDefinition | null>(null)
  const [selectedSectionId, setSelectedSectionId] = useState('')
  const [catalog, setCatalog] = useState<ReportVariableDefinition[]>([])
  const [validation, setValidation] = useState<ReportTemplateValidation | null>(null)
  const [caseId, setCaseId] = useState('')
  const [previewHtml, setPreviewHtml] = useState('')
  const [previewError, setPreviewError] = useState('')
  const [loading, setLoading] = useState(false)
  const load = useCallback(async () => {
    setLoading(true)
    try {
      const item = await getReportTemplate(templateId)
      setDetail(item)
      const requested = requestedVersionId()
      const preferred = item.versions.find((version) => version.template_version_id === requested) || item.versions.find((version) => version.status === 'draft') || item.versions.find((version) => version.is_default) || item.versions[0]
      setSelectedVersionId((current) => item.versions.some((version) => version.template_version_id === current) ? current : preferred?.template_version_id || '')
    } catch (error: any) { message.error(error?.response?.data?.detail || '模板详情加载失败') }
    finally { setLoading(false) }
  }, [templateId])
  useEffect(() => { load() }, [load])
  const version = detail?.versions.find((item) => item.template_version_id === selectedVersionId) || null
  useEffect(() => {
    if (!version) return
    const next = cloneDefinition(version.definition); setDefinition(next); setValidation(null); setPreviewHtml(''); setPreviewError('')
    setSelectedSectionId(next.sections[0]?.section_id || '')
  }, [version])
  useEffect(() => {
    if (!detail) return
    getReportTemplateVariables(detail.process).then((data) => setCatalog([...data.variables, ...data.metrics])).catch(() => setCatalog([]))
  }, [detail])
  const editable = version?.status === 'draft' && detail?.status === 'active'
  const selectedIndex = definition?.sections.findIndex((item) => item.section_id === selectedSectionId) ?? -1
  const selected = selectedIndex >= 0 ? definition?.sections[selectedIndex] : null
  const variableOptions = useMemo(() => catalog.filter((item) => item.value_type !== 'metric').map((item) => ({ value: item.code, label: `${item.name} (${item.code})` })), [catalog])
  const metricOptions = useMemo(() => catalog.filter((item) => item.value_type === 'metric').map((item) => ({ value: item.metric_code, label: `${item.name} (${item.metric_code})` })), [catalog])
  useEffect(() => {
    if (!caseId.trim() || !definition || !version) return
    const timer = window.setTimeout(async () => {
      try {
        const result = await previewReportTemplate(templateId, version.template_version_id, caseId.trim(), definition)
        setPreviewHtml(result.html); setPreviewError('')
      } catch (error: any) { setPreviewError(error?.response?.data?.detail || '预览生成失败') }
    }, 650)
    return () => window.clearTimeout(timer)
  }, [caseId, definition, templateId, version])

  function setSection(changes: Partial<ReportTemplateSection>) {
    if (!definition || selectedIndex < 0 || !editable) return
    const sections = [...definition.sections]; sections[selectedIndex] = { ...sections[selectedIndex], ...changes }
    setDefinition({ ...definition, sections })
  }
  function setConfig(changes: Record<string, unknown>) { if (selected) setSection({ config: { ...selected.config, ...changes } }) }
  function move(direction: -1 | 1) {
    if (!definition || selectedIndex < 0) return
    const target = selectedIndex + direction; if (target < 0 || target >= definition.sections.length) return
    const sections = [...definition.sections]; [sections[selectedIndex], sections[target]] = [sections[target], sections[selectedIndex]]; setDefinition({ ...definition, sections })
  }
  function duplicate() {
    if (!definition || !selected) return
    const copy = JSON.parse(JSON.stringify(selected)) as ReportTemplateSection
    copy.section_id = `${selected.section_id}-copy-${Date.now().toString().slice(-5)}`
    copy.title = `${selected.title}副本`
    const sections = [...definition.sections]; sections.splice(selectedIndex + 1, 0, copy); setDefinition({ ...definition, sections }); setSelectedSectionId(copy.section_id)
  }
  function remove() {
    if (!definition || selectedIndex < 0) return
    const sections = definition.sections.filter((_, index) => index !== selectedIndex); setDefinition({ ...definition, sections }); setSelectedSectionId(sections[Math.min(selectedIndex, sections.length - 1)]?.section_id || '')
  }
  function add(type: ReportTemplateSectionType) {
    if (!definition) return
    const section: ReportTemplateSection = { section_id: `${type}-${Date.now().toString().slice(-7)}`, title: TYPE_LABELS[type], type, enabled: true, show_when: type === 'title' || type === 'fact_table' || type === 'metric_grid' ? 'always' : type.includes('list') || type === 'issue_list' ? 'has_items' : 'non_empty', config: defaultConfig(type) }
    setDefinition({ ...definition, sections: [...definition.sections, section] }); setSelectedSectionId(section.section_id)
  }
  async function validate() {
    if (!definition || !version) return null
    try { const result = await validateReportTemplate(templateId, version.template_version_id, definition); setValidation(result); return result }
    catch (error: any) { message.error(error?.response?.data?.detail || '模板校验失败'); return null }
  }
  async function save() {
    if (!definition || !version || !editable) return null
    try {
      const saved = await saveReportTemplateDraft(templateId, version.template_version_id, definition, version.lock_version)
      message.success('草稿已保存'); await load(); return saved
    } catch (error: any) { message.error(error?.response?.data?.detail || '草稿保存失败'); return null }
  }
  async function publish() {
    if (!definition || !version) return
    const result = await validate(); if (!result?.valid) return
    const saved = await save(); if (!saved) return
    try { await publishReportTemplate(templateId, saved.template_version_id); message.success('模板已发布并设为当前流程默认模板'); await load() }
    catch (error: any) { message.error(error?.response?.data?.detail || '模板发布失败') }
  }
  async function copyDraft() {
    if (!version) return
    try { const draft = await createReportTemplateDraft(templateId, version.template_version_id); message.success('已复制为新草稿'); await load(); setSelectedVersionId(draft.template_version_id) }
    catch (error: any) { message.error(error?.response?.data?.detail || '草稿创建失败') }
  }
  if (!detail || !version || !definition) return <div className="template-page"><Button loading={loading} icon={<ArrowLeftOutlined />} onClick={() => go('/review-center/templates')}>返回模板管理</Button></div>
  return <div className="template-page template-editor-page"><ReviewerIdentityModal />
    <header className="template-page-header"><Space><Button icon={<ArrowLeftOutlined />} onClick={() => go('/review-center/templates')}>返回</Button><div><h1>{detail.name}</h1><p>{detail.template_code} · {PROCESS_LABELS[detail.process]}</p></div></Space><Space wrap><Select value={selectedVersionId} style={{ minWidth: 210 }} onChange={setSelectedVersionId} options={detail.versions.map((item) => ({ value: item.template_version_id, label: `${VERSION_LABELS[item.status]} ${item.version_no ? `V${item.version_no}` : ''}${item.is_default ? ' · 默认' : ''}` }))} />{editable ? <><Button icon={<CheckCircleOutlined />} onClick={validate}>校验</Button><Button icon={<SaveOutlined />} onClick={save}>保存</Button><Button type="primary" icon={<UploadOutlined />} onClick={publish}>发布</Button><Popconfirm title="删除当前草稿？" onConfirm={async () => { await deleteReportTemplateDraft(templateId, version.template_version_id); await load() }}><Button danger icon={<DeleteOutlined />} /></Popconfirm></> : detail.status === 'active' && <Button type="primary" icon={<CopyOutlined />} onClick={copyDraft}>复制为草稿</Button>}{detail.status === 'active' && !detail.is_default && <Popconfirm title="归档该模板？" onConfirm={async () => { await archiveReportTemplate(templateId); await load() }}><Button icon={<StopOutlined />}>归档</Button></Popconfirm>}</Space></header>
    {validation && <Alert className="template-validation" type={validation.valid ? 'success' : 'error'} showIcon message={validation.valid ? '模板校验通过' : `发现 ${validation.errors.length} 个问题`} description={!validation.valid && validation.errors.slice(0, 5).map((item) => <div key={`${item.path}-${item.message}`}>{item.path}：{item.message}</div>)} />}
    <main className="template-workbench">
      <section className="template-section-list" aria-label="模板章节"><div className="template-panel-heading"><strong>章节</strong>{editable && <Select className="template-add-section-select" popupClassName="template-add-section-dropdown" popupMatchSelectWidth={false} size="small" value={undefined} placeholder="新增" suffixIcon={<PlusOutlined />} onChange={add} options={SECTION_TYPE_OPTIONS} />}</div><div className="template-sections">{definition.sections.map((item, index) => <button key={item.section_id} className={`template-section-row${item.section_id === selectedSectionId ? ' active' : ''}${!item.enabled ? ' disabled' : ''}`} onClick={() => setSelectedSectionId(item.section_id)}><span>{index + 1}</span><div><strong>{item.title || TYPE_LABELS[item.type]}</strong><small className={item.type === 'ai_narrative' ? 'template-ai-label' : undefined}>{sectionTypeLabel(item.type)}</small></div></button>)}</div>{editable && selected && <div className="template-section-tools"><Tooltip title="上移"><Button icon={<ArrowUpOutlined />} disabled={selectedIndex === 0} onClick={() => move(-1)} /></Tooltip><Tooltip title="下移"><Button icon={<ArrowDownOutlined />} disabled={selectedIndex === definition.sections.length - 1} onClick={() => move(1)} /></Tooltip><Tooltip title="复制"><Button icon={<CopyOutlined />} onClick={duplicate} /></Tooltip><Tooltip title="删除"><Button danger icon={<DeleteOutlined />} onClick={remove} /></Tooltip></div>}</section>
      <section className="template-properties"><div className="template-panel-heading"><strong>章节属性</strong><Tag>{VERSION_LABELS[version.status]}</Tag></div>{selected ? <SectionProperties section={selected} editable={!!editable} variableOptions={variableOptions} metricOptions={metricOptions} onSection={setSection} onConfig={setConfig} /> : <Empty description="请选择章节" />}</section>
      <section className="template-live-preview"><div className="template-panel-heading"><strong>案件预览</strong><Input value={caseId} onChange={(event) => setCaseId(event.target.value)} placeholder="输入同流程案件ID" allowClear /></div>{previewError && <Alert type="error" showIcon message={previewError} />}{previewHtml ? <iframe title="模板实时预览" srcDoc={previewHtml} /> : <div className="template-structure-preview"><p>输入案件ID后展示真实数据预览</p>{definition.sections.filter((item) => item.enabled).map((item) => <div key={item.section_id}><strong>{item.title}</strong><span className={item.type === 'ai_narrative' ? 'template-ai-label' : undefined}>{sectionTypeLabel(item.type)}</span></div>)}</div>}</section>
    </main>
  </div>
}

function SectionProperties({ section, editable, variableOptions, metricOptions, onSection, onConfig }: { section: ReportTemplateSection; editable: boolean; variableOptions: Array<{ value: string; label: string }>; metricOptions: Array<{ value: string | undefined; label: string }>; onSection: (changes: Partial<ReportTemplateSection>) => void; onConfig: (changes: Record<string, unknown>) => void }) {
  const config = section.config
  const collectionOptions = variableOptions.filter((item) => item.value.startsWith('issues.'))
  const aiOptions = variableOptions
    .filter((item) => item.value.startsWith('ai_analysis.'))
    .map((item) => ({ ...item, label: `大模型生成 · ${item.label}` }))
  return <Form layout="vertical" disabled={!editable} className="template-property-form">
    <Form.Item label="章节标题"><Input value={section.title} onChange={(event) => onSection({ title: event.target.value })} /></Form.Item>
    <div className="template-inline-fields"><Form.Item label={<span>启用 <Tooltip title="启用后，章节才会按显示条件写入新生成报告的 HTML 和 PDF；关闭后该章节完全不展示。"><InfoCircleOutlined className="template-label-help" /></Tooltip></span>}><Switch checked={section.enabled} onChange={(enabled) => onSection({ enabled })} /></Form.Item><Form.Item label="显示条件"><Select value={section.show_when} options={Object.entries(CONDITION_LABELS).map(([value, label]) => ({ value, label }))} onChange={(show_when) => onSection({ show_when })} /></Form.Item></div>
    <div className="template-enable-note">启用后，章节还会按“显示条件”决定是否展示；关闭后不会出现在新生成报告的 HTML 和 PDF 中。</div>
    {section.type === 'title' && <><Form.Item label="报告标题"><Input value={config.title} onChange={(event) => onConfig({ title: event.target.value })} /></Form.Item><Form.Item label="副标题"><Input value={config.subtitle} onChange={(event) => onConfig({ subtitle: event.target.value })} /></Form.Item></>}
    {section.type === 'text' && <Form.Item label="文本内容"><Input.TextArea rows={7} value={config.content} onChange={(event) => onConfig({ content: event.target.value })} /><Select className="template-variable-insert" showSearch placeholder="插入变量" options={variableOptions.filter((item) => !item.value.startsWith('issues.') && !item.value.startsWith('ai_analysis.'))} onChange={(code) => onConfig({ content: `${config.content || ''}{{${code}}}` })} /></Form.Item>}
    {section.type === 'metric_grid' && <Form.Item label="指标"><Select mode="multiple" showSearch value={config.metrics || []} options={metricOptions} onChange={(metrics) => onConfig({ metrics })} /></Form.Item>}
    {section.type === 'ai_narrative' && <><Alert className="template-ai-note" type="info" showIcon message="此字段由大模型在报告生成阶段生成" description="模板只控制是否展示及展示位置。关闭本章节不会取消该字段的模型生成。" /><Form.Item label="AI分析变量（大模型生成）"><Select showSearch value={config.variable} options={aiOptions} onChange={(variable) => onConfig({ variable })} /></Form.Item></>}
    {(section.type === 'issue_list' || section.type === 'incomplete_list') && <Form.Item label="问题集合"><Select value={config.collection} options={collectionOptions} onChange={(collection) => onConfig({ collection })} /></Form.Item>}
    {section.type === 'comments' && <Form.Item label="意见字段"><Select mode="multiple" value={config.fields || []} options={variableOptions.filter((item) => item.value.startsWith('comments.'))} onChange={(fields) => onConfig({ fields })} /></Form.Item>}
    {section.type === 'fact_table' && <FactFields value={config.fields || []} variableOptions={variableOptions.filter((item) => !item.value.startsWith('issues.') && !item.value.startsWith('ai_analysis.'))} onChange={(fields) => onConfig({ fields })} />}
  </Form>
}

function FactFields({ value, variableOptions, onChange }: { value: Array<{ label: string; variable: string; required?: boolean }>; variableOptions: Array<{ value: string; label: string }>; onChange: (value: Array<{ label: string; variable: string; required?: boolean }>) => void }) {
  function update(index: number, changes: Record<string, unknown>) { const next = [...value]; next[index] = { ...next[index], ...changes }; onChange(next) }
  return <div className="template-fact-fields"><div className="template-field-label">表格字段</div>{value.map((field, index) => <div className="template-fact-row" key={`${field.variable}-${index}`}><Input value={field.label} onChange={(event) => update(index, { label: event.target.value })} placeholder="显示名称" /><Select showSearch value={field.variable} options={variableOptions} onChange={(variable) => update(index, { variable })} /><Tooltip title="删除字段"><Button danger icon={<DeleteOutlined />} onClick={() => onChange(value.filter((_, itemIndex) => itemIndex !== index))} /></Tooltip></div>)}<Button block icon={<PlusOutlined />} onClick={() => onChange([...value, { label: '新字段', variable: 'case.product_name', required: false }])}>添加字段</Button></div>
}
