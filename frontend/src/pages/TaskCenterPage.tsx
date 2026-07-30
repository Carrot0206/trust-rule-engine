import { useCallback, useEffect, useMemo, useState } from 'react'
import { Button, DatePicker, Input, Modal, Pagination, Popconfirm, Select, Space, Table, Tag, message } from 'antd'
import { DeleteOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import dayjs, { type Dayjs } from 'dayjs'
import ReviewerIdentityModal from '../components/ReviewerIdentityModal'
import { deleteReviewCase, deleteReviewCases, listReviewCases, retryRuleEngineReview, subscribeRuleEngineEvents } from '../api'
import { PROCESS_LABELS, PROCESS_OPTIONS } from '../components/rule-library/config'
import type { ReviewCase } from '../types'
import './taskCenter.css'


const WORKFLOW_LABELS: Record<string, string> = {
  ai_reviewing: 'AI审核中',
  pending_review: '待人工审查',
  execution_abnormal: '执行异常',
  completed: '已完成',
}

const WORKFLOW_COLORS: Record<string, string> = {
  ai_reviewing: 'processing',
  pending_review: 'warning',
  execution_abnormal: 'error',
  completed: 'success',
}

const EXECUTION_LABELS: Record<string, string> = {
  queued: '等待执行',
  running: '执行中',
  done: '执行完成',
  partial_failed: '部分失败',
  failed: '执行失败',
  cancelled: '已取消',
  interrupted: '已中断',
}

function openCase(caseId: string) {
  window.location.href = `/rule-library/review/${caseId}`
}

function isActive(item: ReviewCase) {
  return item.execution_status === 'queued' || item.execution_status === 'running'
}

function formatDuration(value?: number | null) {
  if (value == null || !Number.isFinite(value)) return '--'
  const seconds = Math.max(0, value)
  if (seconds < 1) return `${seconds.toFixed(1)} 秒`
  if (seconds < 60) return `${Math.round(seconds)} 秒`
  const wholeSeconds = Math.round(seconds)
  const hours = Math.floor(wholeSeconds / 3600)
  const minutes = Math.floor((wholeSeconds % 3600) / 60)
  const remainder = wholeSeconds % 60
  if (hours > 0) return `${hours} 小时 ${minutes} 分`
  return `${minutes} 分 ${remainder} 秒`
}

export default function TaskCenterPage() {
  const [items, setItems] = useState<ReviewCase[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [process, setProcess] = useState('')
  const [workflowStatus, setWorkflowStatus] = useState('')
  const [executionStatus, setExecutionStatus] = useState('')
  const [risk, setRisk] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [keyword, setKeyword] = useState('')
  const [dateRange, setDateRange] = useState<[Dayjs | null, Dayjs | null] | null>(null)
  const [selectedIds, setSelectedIds] = useState<string[]>([])

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await listReviewCases({
        page,
        page_size: pageSize,
        process: process || undefined,
        workflow_status: workflowStatus || undefined,
        execution_status: executionStatus || undefined,
        risk: risk || undefined,
        reviewer: reviewer || undefined,
        keyword: keyword || undefined,
        created_from: dateRange?.[0]?.startOf('day').valueOf() ? dateRange[0]!.startOf('day').valueOf() / 1000 : undefined,
        created_to: dateRange?.[1]?.endOf('day').valueOf() ? dateRange[1]!.endOf('day').valueOf() / 1000 : undefined,
      })
      setItems(data.items)
      setTotal(data.total)
      setSelectedIds((current) => current.filter((caseId) => data.items.some((item) => item.case_id === caseId)))
    } catch (error: any) {
      message.error(error?.response?.data?.detail || error?.message || '任务列表加载失败')
    } finally {
      setLoading(false)
    }
  }, [dateRange, executionStatus, keyword, page, pageSize, process, reviewer, risk, workflowStatus])

  useEffect(() => { load() }, [load])

  useEffect(() => {
    const closers = items
      .filter((item) => item.execution_status === 'queued' || item.execution_status === 'running')
      .map((item) => subscribeRuleEngineEvents(item.latest_task_id, (eventType) => {
        if (eventType.startsWith('task_')) load()
      }, load))
    return () => closers.forEach((close) => close())
  }, [items, load])

  const refreshAfterDelete = useCallback(async (deletedCount: number) => {
    setSelectedIds([])
    if (deletedCount >= items.length && page > 1) setPage((current) => current - 1)
    else await load()
  }, [items.length, load, page])

  const deleteOne = useCallback(async (caseId: string) => {
    try {
      const result = await deleteReviewCase(caseId)
      message.success('任务已删除')
      await refreshAfterDelete(result.deleted_count)
    } catch (error: any) {
      message.error(error?.response?.data?.detail || '任务删除失败')
    }
  }, [refreshAfterDelete])

  function confirmBatchDelete() {
    Modal.confirm({
      title: `确认删除选中的 ${selectedIds.length} 个任务？`,
      content: '将同时删除案件的全部历史运行、人工处置和正式报告；已上传材料不会删除。',
      okText: '批量删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          const result = await deleteReviewCases(selectedIds)
          message.success(`已删除 ${result.deleted_count} 个任务`)
          await refreshAfterDelete(result.deleted_count)
        } catch (error: any) {
          message.error(error?.response?.data?.detail || '批量删除失败')
          throw error
        }
      },
    })
  }

  const columns = useMemo(() => [
    {
      title: '产品信息',
      key: 'product',
      width: 220,
      render: (_: unknown, item: ReviewCase) => (
        <button className="task-product-link" type="button" onClick={() => openCase(item.case_id)}>
          <strong>{item.product_name || '未命名产品'}</strong>
          <span>{item.product_code || item.case_id}</span>
        </button>
      ),
    },
    { title: '申报机构', dataIndex: 'institution_name', width: 170, render: (value: string) => <span className="task-cell-text">{value || '-'}</span> },
    { title: '登记流程', dataIndex: 'process', width: 110, render: (value: keyof typeof PROCESS_LABELS) => <span className="task-cell-text">{PROCESS_LABELS[value] || value}</span> },
    {
      title: '业务状态', dataIndex: 'workflow_status',
      width: 120,
      render: (value: string) => <Tag color={WORKFLOW_COLORS[value]}>{WORKFLOW_LABELS[value] || value}</Tag>,
    },
    {
      title: '执行进度', key: 'execution',
      width: 150,
      render: (_: unknown, item: ReviewCase) => (
        <span className="task-execution-progress">
          <Tag>{EXECUTION_LABELS[item.execution_status] || item.execution_status}</Tag>
          {item.completed_rule_count ?? 0}/{item.rule_count ?? 0}
        </span>
      ),
    },
    {
      title: 'AI审核用时', key: 'ai_review_duration',
      width: 120,
      render: (_: unknown, item: ReviewCase) => (
        <span className={isActive(item) ? 'task-duration-running' : 'task-cell-nowrap'}>
          {isActive(item) ? '计时中' : formatDuration(item.ai_review_duration_seconds)}
        </span>
      ),
    },
    {
      title: '风险', dataIndex: 'overall_risk',
      width: 90,
      render: (value: string) => value ? <Tag color={value === '高风险' ? 'error' : value === '中风险' ? 'warning' : 'success'}>{value}</Tag> : '-',
    },
    {
      title: '处置进度', key: 'disposition',
      width: 105,
      render: (_: unknown, item: ReviewCase) => `${item.disposed_count}/${item.issue_count}`,
    },
    { title: '审查员', dataIndex: 'reviewer', width: 90, render: (value: string) => value || '-' },
    {
      title: '更新时间', dataIndex: 'updated_at',
      width: 135,
      render: (value: number) => <span className="task-cell-nowrap">{value ? dayjs.unix(value).format('YYYY-MM-DD HH:mm') : '-'}</span>,
    },
    {
      title: '操作', key: 'actions',
      width: 140,
      render: (_: unknown, item: ReviewCase) => (
        <Space className="task-actions" size={0}>
          <Button type="link" size="small" onClick={() => openCase(item.case_id)}>查看</Button>
          {['partial_failed', 'failed', 'interrupted'].includes(item.execution_status) && (
            <Button
              type="link"
              size="small"
              onClick={async () => {
                try {
                  await retryRuleEngineReview(item.latest_task_id)
                  message.success('已重新提交失败规则')
                  load()
                } catch (error: any) {
                  message.error(error?.response?.data?.detail || '重试失败')
                }
              }}
            >重试</Button>
          )}
          <Popconfirm
            title="确认删除该任务？"
            description="将删除该案件的全部运行、处置和报告，上传材料保留。"
            okText="删除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            disabled={isActive(item)}
            onConfirm={() => deleteOne(item.case_id)}
          >
            <Button type="link" danger size="small" disabled={isActive(item)}>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ], [deleteOne, load])

  function reset() {
    setProcess('')
    setWorkflowStatus('')
    setExecutionStatus('')
    setRisk('')
    setReviewer('')
    setKeyword('')
    setDateRange(null)
    setPage(1)
  }

  return (
    <div className="task-center-page">
      <ReviewerIdentityModal />
      <header className="task-center-header">
        <div>
          <h1>审核任务中心</h1>
          <p>集中查看规则执行、人工处置与正式报告进度</p>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
          <Button type="primary" icon={<PlusOutlined />} href="/rule-library/review">发起审核</Button>
        </Space>
      </header>
      <section className="task-filter-panel">
        <Select allowClear placeholder="登记流程" options={PROCESS_OPTIONS} value={process || undefined} onChange={(value) => { setProcess(value || ''); setPage(1) }} />
        <Select allowClear placeholder="业务状态" value={workflowStatus || undefined} onChange={(value) => { setWorkflowStatus(value || ''); setPage(1) }} options={Object.entries(WORKFLOW_LABELS).map(([value, label]) => ({ value, label }))} />
        <Select allowClear placeholder="执行状态" value={executionStatus || undefined} onChange={(value) => { setExecutionStatus(value || ''); setPage(1) }} options={Object.entries(EXECUTION_LABELS).map(([value, label]) => ({ value, label }))} />
        <Select allowClear placeholder="风险等级" value={risk || undefined} onChange={(value) => { setRisk(value || ''); setPage(1) }} options={['高风险', '中风险', '低风险'].map((value) => ({ value, label: value }))} />
        <Input placeholder="审查员" value={reviewer} onChange={(event) => { setReviewer(event.target.value); setPage(1) }} />
        <DatePicker.RangePicker value={dateRange} onChange={(value) => { setDateRange(value); setPage(1) }} />
        <Input.Search placeholder="产品、机构、案件或任务ID" allowClear value={keyword} onChange={(event) => setKeyword(event.target.value)} onSearch={() => { setPage(1); load() }} />
        <Button onClick={reset}>重置</Button>
      </section>
      <section className="task-table-panel">
        {selectedIds.length > 0 && (
          <div className="task-batch-bar">
            <span>已选择 {selectedIds.length} 个任务</span>
            <Button danger size="small" icon={<DeleteOutlined />} onClick={confirmBatchDelete}>批量删除</Button>
          </div>
        )}
        <Table
          rowKey="case_id"
          loading={loading}
          columns={columns}
          dataSource={items}
          pagination={false}
          scroll={{ x: 1480 }}
          rowSelection={{
            selectedRowKeys: selectedIds,
            onChange: (keys) => setSelectedIds(keys.map(String)),
            getCheckboxProps: (item) => ({ disabled: isActive(item), name: item.case_id }),
          }}
          locale={{ emptyText: '暂无审核案件，点击“发起审核”创建第一条任务' }}
        />
        <Pagination current={page} pageSize={pageSize} total={total} showSizeChanger showTotal={(value) => `共 ${value} 条`} onChange={(next, size) => { setPage(next); setPageSize(size) }} />
      </section>
    </div>
  )
}
