import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Descriptions, Input, Modal, Pagination, Popconfirm, Select, Space, Table, Tag, Tooltip, message } from 'antd'
import { ArrowLeftOutlined, CopyOutlined, DeleteOutlined, DownloadOutlined, EyeOutlined, FileSearchOutlined, FileSyncOutlined, ReloadOutlined, StopOutlined, UploadOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import ReviewerIdentityModal from '../components/ReviewerIdentityModal'
import {
  deleteDraftReport,
  getReportCenterDetail,
  listReportTemplates,
  listReportCenter,
  publishReportVersion,
  regenerateReport,
  reportCenterHtmlUrl,
  reportCenterPdfUrl,
  voidReportVersion,
} from '../api'
import { PROCESS_LABELS, PROCESS_OPTIONS } from '../components/rule-library/config'
import type { ReportCenterItem, ReportDetail, ReportTemplateListItem } from '../types'
import './reportCenter.css'


const VERSION_LABELS = { draft: '草稿', published: '已发布', superseded: '已替代', voided: '已作废' }
const VERSION_COLORS = { draft: 'default', published: 'success', superseded: 'processing', voided: 'error' }
const JOB_LABELS = { pending: '等待生成', running: '生成中', succeeded: '生成成功', failed: '生成失败' }

function reportIdFromPath() {
  const match = window.location.pathname.match(/\/reports\/([^/]+)/)
  return match ? decodeURIComponent(match[1]) : ''
}

function go(path: string) {
  window.history.pushState({}, '', path)
  window.dispatchEvent(new PopStateEvent('popstate'))
}

function compactIdentifier(value: string) {
  return value.length > 24 ? `${value.slice(0, 13)}...${value.slice(-6)}` : value
}

function AutoSizingReportFrame({ src }: { src: string }) {
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const observerRef = useRef<ResizeObserver | null>(null)
  const [height, setHeight] = useState(720)

  const stopObserving = useCallback(() => {
    observerRef.current?.disconnect()
    observerRef.current = null
  }, [])

  useEffect(() => {
    setHeight(720)
    return stopObserving
  }, [src, stopObserving])

  const syncHeight = useCallback(() => {
    const documentNode = iframeRef.current?.contentDocument
    if (!documentNode) return
    const nextHeight = Math.max(documentNode.body?.scrollHeight || 0, documentNode.documentElement.scrollHeight || 0)
    if (nextHeight > 0) setHeight(Math.ceil(nextHeight))
  }, [])

  const handleLoad = useCallback(() => {
    stopObserving()
    syncHeight()
    const documentNode = iframeRef.current?.contentDocument
    if (!documentNode || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(syncHeight)
    observer.observe(documentNode.documentElement)
    if (documentNode.body) observer.observe(documentNode.body)
    observerRef.current = observer
  }, [stopObserving, syncHeight])

  return <section className="report-preview-frame">
    <iframe ref={iframeRef} title="报告 HTML 预览" src={src} style={{ height }} scrolling="no" onLoad={handleLoad} />
  </section>
}

export default function ReportCenterPage() {
  const [reportId, setReportId] = useState(reportIdFromPath)
  useEffect(() => {
    const onPopState = () => setReportId(reportIdFromPath())
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])
  return reportId ? <ReportDetailView reportId={reportId} /> : <ReportList />
}

function ReportList() {
  const [items, setItems] = useState<ReportCenterItem[]>([])
  const [loading, setLoading] = useState(false)
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [keyword, setKeyword] = useState('')
  const [process, setProcess] = useState('')
  const [status, setStatus] = useState('')
  const [templateId, setTemplateId] = useState('')
  const [templates, setTemplates] = useState<ReportTemplateListItem[]>([])
  useEffect(() => { listReportTemplates({ page_size: 100 }).then((data) => setTemplates(data.items)).catch(() => setTemplates([])) }, [])
  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await listReportCenter({ page, page_size: pageSize, keyword: keyword || undefined, process: process || undefined, status: status || undefined, template_id: templateId || undefined })
      setItems(data.items); setTotal(data.total)
    } catch (error: any) {
      message.error(error?.response?.data?.detail || '报告列表加载失败')
    } finally { setLoading(false) }
  }, [keyword, page, pageSize, process, status, templateId])
  useEffect(() => { load() }, [load])
  useEffect(() => {
    if (!items.some((item) => ['pending', 'running'].includes(item.job_status || ''))) return
    const timer = window.setInterval(load, 2000)
    return () => window.clearInterval(timer)
  }, [items, load])
  const columns = useMemo(() => [
    { title: '产品信息', key: 'product', render: (_: unknown, item: ReportCenterItem) => <button className="report-link" onClick={() => go(`/review-center/reports/${item.report_id}`)}><strong>{item.product_name || '未命名产品'}</strong><span>{item.product_code || item.case_id}</span></button> },
    { title: '申报机构', dataIndex: 'institution_name', render: (value: string) => value || '-' },
    { title: '登记流程', dataIndex: 'process', render: (value: keyof typeof PROCESS_LABELS) => PROCESS_LABELS[value] || value },
    { title: '报告状态', dataIndex: 'status', render: (value: keyof typeof VERSION_LABELS) => <Tag color={VERSION_COLORS[value]}>{VERSION_LABELS[value]}</Tag> },
    { title: '生成状态', key: 'job', render: (_: unknown, item: ReportCenterItem) => item.job_status ? <Tag color={item.job_status === 'failed' ? 'error' : item.job_status === 'succeeded' ? 'success' : 'processing'}>{JOB_LABELS[item.job_status]}</Tag> : '-' },
    { title: '版本', dataIndex: 'version_no', render: (value: number | null) => value ? `V${value}` : '未发布' },
    { title: '报告模板', key: 'template', render: (_: unknown, item: ReportCenterItem) => item.template_name ? <span>{item.template_name} {item.template_version_no ? `V${item.template_version_no}` : ''}</span> : '历史固定模板' },
    { title: '审查员', dataIndex: 'reviewer', render: (value: string) => value || '-' },
    { title: '更新时间', dataIndex: 'updated_at', render: (value: number) => dayjs.unix(value).format('YYYY-MM-DD HH:mm') },
    { title: '操作', key: 'action', render: (_: unknown, item: ReportCenterItem) => <Button type="link" icon={<EyeOutlined />} onClick={() => go(`/review-center/reports/${item.report_id}`)}>查看</Button> },
  ], [])
  return <div className="report-center-page"><ReviewerIdentityModal />
    <header className="report-center-header"><div><h1>报告中心</h1><p>统一管理审核报告生成、版本发布与归档</p></div><Space><Button onClick={() => go('/review-center/templates')}>模板管理</Button><Button icon={<ReloadOutlined />} onClick={load}>刷新</Button></Space></header>
    <section className="report-filters">
      <Select allowClear placeholder="登记流程" value={process || undefined} options={PROCESS_OPTIONS} onChange={(value) => { setProcess(value || ''); setPage(1) }} />
      <Select allowClear placeholder="报告状态" value={status || undefined} options={Object.entries(VERSION_LABELS).map(([value, label]) => ({ value, label }))} onChange={(value) => { setStatus(value || ''); setPage(1) }} />
      <Select allowClear showSearch optionFilterProp="label" placeholder="报告模板" value={templateId || undefined} options={templates.map((item) => ({ value: item.template_id, label: item.name }))} onChange={(value) => { setTemplateId(value || ''); setPage(1) }} />
      <Input.Search allowClear placeholder="产品、机构、案件编号" value={keyword} onChange={(event) => setKeyword(event.target.value)} onSearch={() => { setPage(1); load() }} />
    </section>
    <section className="report-table"><Table rowKey="report_id" loading={loading} columns={columns} dataSource={items} pagination={false} scroll={{ x: 1100 }} locale={{ emptyText: '暂无报告；可在审核页面试生成或完成审查后创建' }} />
      <Pagination responsive current={page} pageSize={pageSize} total={total} showSizeChanger showTotal={(value) => `共 ${value} 条`} onChange={(next, size) => { setPage(next); setPageSize(size) }} />
    </section>
  </div>
}

function ReportDetailView({ reportId }: { reportId: string }) {
  const [detail, setDetail] = useState<ReportDetail | null>(null)
  const [selectedId, setSelectedId] = useState('')
  const [loading, setLoading] = useState(false)
  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await getReportCenterDetail(reportId)
      setDetail(data)
      setSelectedId((current) => data.versions.some((item) => item.report_version_id === current) ? current : (data.current_published_version_id || data.versions[0]?.report_version_id || ''))
    } catch (error: any) { message.error(error?.response?.data?.detail || '报告详情加载失败') }
    finally { setLoading(false) }
  }, [reportId])
  useEffect(() => { load() }, [load])
  const selected = detail?.versions.find((item) => item.report_version_id === selectedId)
  useEffect(() => {
    if (!selected || !['pending', 'running'].includes(selected.job_status || '')) return
    const timer = window.setInterval(load, 1800)
    return () => window.clearInterval(timer)
  }, [load, selected])
  async function act(action: () => Promise<unknown>, success: string) {
    try { await action(); message.success(success); await load() }
    catch (error: any) { message.error(error?.response?.data?.detail || '操作失败') }
  }
  if (!detail) return <div className="report-center-page"><Button loading={loading} icon={<ArrowLeftOutlined />} onClick={() => go('/review-center/reports')}>返回报告中心</Button></div>
  return <div className="report-center-page"><ReviewerIdentityModal />
    <header className="report-detail-header"><Space><Button icon={<ArrowLeftOutlined />} onClick={() => go('/review-center/reports')}>返回</Button><div><h1>{detail.product_name || '审核报告'}</h1><p className="report-case-line"><code title={detail.case_id}>{compactIdentifier(detail.case_id)}</code><Tooltip title="复制完整案件编号"><Button type="text" size="small" aria-label="复制完整案件编号" icon={<CopyOutlined />} onClick={() => navigator.clipboard.writeText(detail.case_id).then(() => message.success('案件编号已复制'))} /></Tooltip><span>·</span><span>{PROCESS_LABELS[detail.process]}</span></p></div></Space><Space><Button icon={<FileSearchOutlined />} onClick={() => go(`/rule-library/review/${detail.case_id}`)}>返回案件</Button><Button icon={<ReloadOutlined />} loading={loading} onClick={load}>刷新</Button></Space></header>
    <section className="report-version-bar"><Select value={selectedId} style={{ minWidth: 300 }} onChange={setSelectedId} options={detail.versions.map((item) => ({ value: item.report_version_id, label: `${item.version_no ? `V${item.version_no}` : '草稿'} · ${VERSION_LABELS[item.status]} · ${dayjs.unix(item.created_at).format('MM-DD HH:mm')}` }))} />
      {selected && <Space wrap>
        <Tag color={VERSION_COLORS[selected.status]}>{VERSION_LABELS[selected.status]}</Tag>
        {selected.job_status && <Tag color={selected.job_status === 'failed' ? 'error' : selected.job_status === 'succeeded' ? 'success' : 'processing'}>{JOB_LABELS[selected.job_status]}</Tag>}
        <Button icon={<FileSyncOutlined />} disabled={['pending', 'running'].includes(selected.job_status || '')} onClick={() => act(() => regenerateReport(reportId, selected.report_version_id), '已创建新的生成草稿')}>重新生成</Button>
        {selected.status === 'draft' && selected.job_status === 'succeeded' && <Button type="primary" icon={<UploadOutlined />} onClick={() => act(() => publishReportVersion(reportId, selected.report_version_id), '报告已发布')}>发布</Button>}
        {['published', 'superseded'].includes(selected.status) && <Button icon={<DownloadOutlined />} href={reportCenterPdfUrl(reportId, selected.report_version_id)}>PDF</Button>}
        {['published', 'superseded'].includes(selected.status) && <Button danger icon={<StopOutlined />} onClick={() => Modal.confirm({ title: '作废该正式版本？', content: <Input id="void-reason" placeholder="请输入作废原因" />, okText: '作废', okType: 'danger', onOk: () => { const reason = (document.getElementById('void-reason') as HTMLInputElement)?.value || ''; return act(() => voidReportVersion(reportId, selected.report_version_id, reason), '报告已作废') } })}>作废</Button>}
        {selected.status === 'draft' && !['pending', 'running'].includes(selected.job_status || '') && <Popconfirm title="删除该草稿？" onConfirm={() => act(() => deleteDraftReport(reportId, selected.report_version_id), '草稿已删除')}><Button danger icon={<DeleteOutlined />}>删除</Button></Popconfirm>}
      </Space>}
    </section>
    {selected?.job_error && <Alert type={selected.job_status === 'failed' ? 'error' : 'warning'} showIcon message={selected.job_error} />}
    <Descriptions className="report-summary" bordered size="small" column={{ xs: 1, sm: 1, md: 2 }} items={[{ key: 'product', label: '产品编号', children: <code>{detail.product_code || '-'}</code> }, { key: 'institution', label: '申报机构', children: detail.institution_name || '-' }, { key: 'reviewer', label: '审查员', children: detail.reviewer || '-' }, { key: 'template', label: '报告模板', children: selected?.template_name ? <Button type="link" onClick={() => go(`/review-center/templates/${selected.template_id}?version=${selected.template_version_id}`)}>{selected.template_name} {selected.template_version_no ? `V${selected.template_version_no}` : ''}</Button> : '历史固定模板' }]} />
    {selected && <AutoSizingReportFrame src={reportCenterHtmlUrl(reportId, selected.report_version_id)} />}
  </div>
}
