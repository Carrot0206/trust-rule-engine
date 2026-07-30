import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert,
  Button,
  DatePicker,
  Empty,
  Input,
  Pagination,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Tooltip,
  message,
} from 'antd'
import {
  BarChartOutlined,
  InfoCircleOutlined,
  ReloadOutlined,
  SwapOutlined,
} from '@ant-design/icons'
import dayjs, { type Dayjs } from 'dayjs'
import {
  getMetricDefinitions,
  getMetricFilterOptions,
  getMetricOverview,
  getMetricTrends,
  getReportMetrics,
  getRuleMetrics,
} from '../api'
import { PROCESS_LABELS, PROCESS_OPTIONS } from '../components/rule-library/config'
import type {
  MetricDefinition,
  MetricFilterOptions,
  MetricOverview,
  MetricTrendSeries,
  MetricTrends,
  MetricValue,
  ReportMetricResponse,
  RuleMetricItem,
  RuleMetricResponse,
} from '../types'
import './metricCenter.css'


const { RangePicker } = DatePicker
const CHART_COLORS = ['#35419a', '#16856b', '#c57917', '#b33b4a', '#65758b']
const OVERVIEW_CODES = [
  'case.created_count',
  'case.completed_count',
  'case.completion_rate',
  'case.pending_review_count',
  'review.adoption_rate',
  'review.incomplete_rate',
]
const QUALITY_CODES = [
  'review.ai_issue_count',
  'review.confirmed_issue_count',
  'review.ignored_rate',
  'review.false_positive_rate',
  'review.manual_issue_count',
]
const EFFICIENCY_CODES = [
  'review.ai_duration_avg',
  'review.human_duration_avg',
  'review.total_duration_avg',
  'review.pending_age_avg',
]

function formatValue(value: number | null, unit: string) {
  if (value === null || value === undefined) return '--'
  if (unit === '%') return `${value.toLocaleString()}%`
  if (unit === '秒') {
    if (value >= 86400) return `${(value / 86400).toFixed(1)} 天`
    if (value >= 3600) return `${(value / 3600).toFixed(1)} 小时`
    if (value >= 60) return `${(value / 60).toFixed(1)} 分钟`
  }
  return `${value.toLocaleString()} ${unit}`
}

function MetricCard({ metric, definition }: { metric?: MetricValue; definition?: MetricDefinition }) {
  if (!metric) return null
  const denominator = metric.denominator === null ? '' : `分子 ${metric.numerator ?? 0} / 分母 ${metric.denominator}`
  return <article className="metric-card">
    <div className="metric-card-label">
      <span>{metric.name}</span>
      {definition && <Tooltip title={<><div>{definition.description}</div><div className="metric-tooltip-formula">{definition.formula}</div></>}><InfoCircleOutlined /></Tooltip>}
    </div>
    <strong>{formatValue(metric.value, metric.unit)}</strong>
    <p>{denominator || `有效样本 ${metric.sample_count ?? 0}`}</p>
  </article>
}

function MetricGrid({ codes, values, definitions }: {
  codes: string[]
  values: Map<string, MetricValue>
  definitions: Map<string, MetricDefinition>
}) {
  return <div className="metric-card-grid">
    {codes.map((code) => <MetricCard key={code} metric={values.get(code)} definition={definitions.get(code)} />)}
  </div>
}

function TrendChart({ series }: { series: MetricTrendSeries[] }) {
  const values = series.flatMap((item) => item.points.map((point) => point.value).filter((value): value is number => value !== null))
  if (!series.length || !values.length) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前筛选条件下暂无趋势数据" />
  const max = Math.max(...values, 1)
  const width = 760
  const height = 230
  const padding = 26
  return <div className="metric-trend">
    <div className="metric-chart-legend">
      {series.map((item, index) => <span key={item.code}><i style={{ background: CHART_COLORS[index % CHART_COLORS.length] }} />{item.name}</span>)}
    </div>
    <svg viewBox={`0 0 ${width} ${height}`} className="metric-chart-svg" role="img" aria-label="指标趋势图">
      {[0, 0.25, 0.5, 0.75, 1].map((ratio) => <line key={ratio} x1={padding} x2={width - padding} y1={padding + ratio * (height - padding * 2)} y2={padding + ratio * (height - padding * 2)} className="metric-grid-line" />)}
      {series.map((item, seriesIndex) => {
        const count = Math.max(item.points.length - 1, 1)
        const points = item.points.map((point, index) => {
          const x = padding + index * (width - padding * 2) / count
          const y = point.value === null ? height - padding : height - padding - point.value / max * (height - padding * 2)
          return `${x},${y}`
        }).join(' ')
        return <g key={item.code}>
          <polyline points={points} fill="none" stroke={CHART_COLORS[seriesIndex % CHART_COLORS.length]} strokeWidth="3" strokeLinejoin="round" />
          {item.points.map((point, index) => {
            if (point.value === null) return null
            const x = padding + index * (width - padding * 2) / count
            const y = height - padding - point.value / max * (height - padding * 2)
            return <circle key={point.period_start} cx={x} cy={y} r="3.5" fill={CHART_COLORS[seriesIndex % CHART_COLORS.length]}><title>{`${point.period_start} ${item.name}: ${formatValue(point.value, item.unit)}`}</title></circle>
          })}
        </g>
      })}
    </svg>
    <div className="metric-chart-axis"><span>{series[0]?.points[0]?.period_start}</span><span>{series[0]?.points.at(-1)?.period_end}</span></div>
  </div>
}

function ReportBars({ data }: { data: ReportMetricResponse['trend'] }) {
  if (!data.length) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无报告生成趋势" />
  const max = Math.max(...data.map((item) => item.generated), 1)
  return <div className="report-bars" role="img" aria-label="报告生成趋势">
    {data.map((item) => <div className="report-bar-column" key={item.date}>
      <Tooltip title={`${item.date}：生成 ${item.generated}，成功 ${item.succeeded}，回退 ${item.fallback}，预览 ${item.preview}，下载 ${item.download}`}>
        <div className="report-bar-track"><i style={{ height: `${Math.max(item.generated / max * 100, item.generated ? 6 : 0)}%` }} /></div>
      </Tooltip>
      <span>{item.date.slice(5)}</span>
    </div>)}
  </div>
}

export default function MetricCenterPage() {
  const [period, setPeriod] = useState<[Dayjs, Dayjs]>([dayjs().subtract(29, 'day'), dayjs()])
  const [process, setProcess] = useState('')
  const [institution, setInstitution] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [definitions, setDefinitions] = useState<MetricDefinition[]>([])
  const [options, setOptions] = useState<MetricFilterOptions | null>(null)
  const [overview, setOverview] = useState<MetricOverview | null>(null)
  const [trends, setTrends] = useState<MetricTrends | null>(null)
  const [reports, setReports] = useState<ReportMetricResponse | null>(null)
  const [rules, setRules] = useState<RuleMetricResponse | null>(null)
  const [rulePage, setRulePage] = useState(1)
  const [rulePageSize, setRulePageSize] = useState(20)
  const [ruleKeyword, setRuleKeyword] = useState('')
  const [ruleMethod, setRuleMethod] = useState('')
  const [ruleSort, setRuleSort] = useState('rule.execution_count')
  const [ruleOrder, setRuleOrder] = useState<'asc' | 'desc'>('desc')
  const [definitionKeyword, setDefinitionKeyword] = useState('')
  const [definitionTopic, setDefinitionTopic] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const commonParams = useMemo(() => ({
    date_from: period[0].format('YYYY-MM-DD'),
    date_to: period[1].format('YYYY-MM-DD'),
    process: process || undefined,
    institution_name: institution || undefined,
    reviewer: reviewer || undefined,
  }), [institution, period, process, reviewer])

  const loadReferenceData = useCallback(async () => {
    try {
      const [definitionData, filterData] = await Promise.all([
        getMetricDefinitions(), getMetricFilterOptions(),
      ])
      setDefinitions(definitionData.items)
      setOptions(filterData)
    } catch (requestError: any) {
      message.error(requestError?.response?.data?.detail || '指标基础数据加载失败')
    }
  }, [])

  const loadDashboard = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [overviewData, trendData, reportData] = await Promise.all([
        getMetricOverview(commonParams),
        getMetricTrends({ ...commonParams, metric_codes: 'case.created_count,case.completed_count,review.ai_issue_count,review.confirmed_issue_count', granularity: 'day' }),
        getReportMetrics(commonParams),
      ])
      setOverview(overviewData)
      setTrends(trendData)
      setReports(reportData)
    } catch (requestError: any) {
      setError(requestError?.response?.data?.detail || '指标数据加载失败')
    } finally {
      setLoading(false)
    }
  }, [commonParams])

  const loadRules = useCallback(async () => {
    try {
      setRules(await getRuleMetrics({
        ...commonParams,
        page: rulePage,
        page_size: rulePageSize,
        keyword: ruleKeyword || undefined,
        execution_method: ruleMethod || undefined,
        sort_by: ruleSort,
        sort_order: ruleOrder,
      }))
    } catch (requestError: any) {
      message.error(requestError?.response?.data?.detail || '规则效能数据加载失败')
    }
  }, [commonParams, ruleKeyword, ruleMethod, ruleOrder, rulePage, rulePageSize, ruleSort])

  useEffect(() => { loadReferenceData() }, [loadReferenceData])
  useEffect(() => { loadDashboard() }, [loadDashboard])
  useEffect(() => { loadRules() }, [loadRules])

  const definitionMap = useMemo(() => new Map(definitions.map((item) => [item.code, item])), [definitions])
  const overviewValues = useMemo(() => new Map((overview?.metrics || []).map((item) => [item.code, item])), [overview])
  const reportValues = useMemo(() => new Map((reports?.metrics || []).map((item) => [item.code, item])), [reports])
  const visibleDefinitions = useMemo(() => definitions.filter((item) =>
    (!definitionTopic || item.topic === definitionTopic)
    && (!definitionKeyword || `${item.code}${item.name}${item.description}`.toLowerCase().includes(definitionKeyword.toLowerCase())),
  ), [definitionKeyword, definitionTopic, definitions])

  const ruleColumns = [
    { title: '规则', key: 'rule', width: 270, render: (_: unknown, item: RuleMetricItem) => <div className="metric-rule-name"><strong>{item.rule_name || item.rule_id}</strong><span>{item.rule_id}</span></div> },
    { title: '方式', dataIndex: 'execution_methods', width: 110, render: (values: string[]) => <Space size={4}>{values.map((value) => <Tag key={value}>{value}</Tag>)}</Space> },
    { title: '执行次数', key: 'executions', width: 100, render: (_: unknown, item: RuleMetricItem) => item.metrics['rule.execution_count'] ?? '--' },
    { title: '命中率', key: 'hit', width: 100, render: (_: unknown, item: RuleMetricItem) => formatValue(item.metrics['rule.hit_rate'], '%') },
    { title: '采纳率', key: 'adoption', width: 100, render: (_: unknown, item: RuleMetricItem) => <Tooltip title={`已处置问题样本 ${item.samples.disposed_issues}`}>{formatValue(item.metrics['rule.adoption_rate'], '%')}</Tooltip> },
    { title: '误报率', key: 'falsePositive', width: 100, render: (_: unknown, item: RuleMetricItem) => formatValue(item.metrics['rule.false_positive_rate'], '%') },
    { title: '未完整判断率', key: 'incomplete', width: 125, render: (_: unknown, item: RuleMetricItem) => formatValue(item.metrics['rule.incomplete_rate'], '%') },
    { title: '平均耗时', key: 'duration', width: 110, render: (_: unknown, item: RuleMetricItem) => formatValue(item.metrics['rule.duration_avg'], '秒') },
  ]

  const definitionColumns = [
    { title: '指标', key: 'metric', width: 250, render: (_: unknown, item: MetricDefinition) => <div className="metric-rule-name"><strong>{item.name}</strong><span>{item.code}</span></div> },
    { title: '主题', dataIndex: 'topic', width: 110, render: (value: string) => <Tag>{value}</Tag> },
    { title: '业务口径', dataIndex: 'description', width: 300 },
    { title: '计算公式', dataIndex: 'formula', width: 280 },
    { title: '单位', dataIndex: 'unit', width: 80 },
    { title: '时间字段', dataIndex: 'time_field', width: 210 },
    { title: '版本', dataIndex: 'version', width: 80 },
  ]

  const tabItems = [
    { key: 'overview', label: '业务概览', children: <div className="metric-tab-content">
      <MetricGrid codes={OVERVIEW_CODES} values={overviewValues} definitions={definitionMap} />
      <section className="metric-section"><div className="metric-section-heading"><h2>业务与质量趋势</h2><span>按日统计</span></div><TrendChart series={trends?.series || []} /></section>
      <section className="metric-section"><div className="metric-section-heading"><h2>审核质量</h2><span>人工处置口径</span></div><MetricGrid codes={QUALITY_CODES} values={overviewValues} definitions={definitionMap} /></section>
      <section className="metric-section"><div className="metric-section-heading"><h2>处理效率</h2><span>仅统计具备完整时间的数据</span></div><MetricGrid codes={EFFICIENCY_CODES} values={overviewValues} definitions={definitionMap} /></section>
    </div> },
    { key: 'rules', label: '规则效能', children: <div className="metric-tab-content">
      <section className="metric-toolbar">
        <Input.Search allowClear placeholder="规则编号或名称" value={ruleKeyword} onChange={(event) => setRuleKeyword(event.target.value)} onSearch={() => { setRulePage(1); loadRules() }} />
        <Select allowClear placeholder="执行方式" value={ruleMethod || undefined} options={[{ value: 'script', label: '脚本' }, { value: 'ai', label: 'AI' }, { value: 'ai_fallback', label: 'AI回退' }]} onChange={(value) => { setRuleMethod(value || ''); setRulePage(1) }} />
        <Select value={ruleSort} options={[{ value: 'rule.execution_count', label: '按执行次数' }, { value: 'rule.hit_rate', label: '按命中率' }, { value: 'rule.adoption_rate', label: '按采纳率' }, { value: 'rule.false_positive_rate', label: '按误报率' }, { value: 'rule.incomplete_rate', label: '按未完整判断率' }, { value: 'rule.duration_avg', label: '按耗时' }]} onChange={(value) => { setRuleSort(value); setRulePage(1) }} />
        <Button icon={<SwapOutlined rotate={90} />} onClick={() => setRuleOrder((value) => value === 'desc' ? 'asc' : 'desc')}>{ruleOrder === 'desc' ? '降序' : '升序'}</Button>
      </section>
      <section className="metric-table-section"><Table rowKey="rule_id" columns={ruleColumns} dataSource={rules?.items || []} pagination={false} scroll={{ x: 1050 }} locale={{ emptyText: '当前筛选条件下暂无规则执行数据' }} /><Pagination responsive current={rulePage} pageSize={rulePageSize} total={rules?.total || 0} showSizeChanger showTotal={(value) => `共 ${value} 条规则`} onChange={(next, size) => { setRulePage(next); setRulePageSize(size) }} /></section>
    </div> },
    { key: 'reports', label: '报告服务', children: <div className="metric-tab-content">
      <MetricGrid codes={['report.generated_count', 'report.published_count', 'report.generation_success_rate', 'report.fallback_rate', 'report.retry_rate', 'report.duration_avg']} values={reportValues} definitions={definitionMap} />
      <section className="metric-section"><div className="metric-section-heading"><h2>报告生成趋势</h2><span>生成任务、访问与下载</span></div><ReportBars data={reports?.trend || []} /></section>
      <section className="metric-section"><div className="metric-section-heading"><h2>模型与访问消耗</h2><span>当前统计期间</span></div><MetricGrid codes={['report.input_tokens', 'report.output_tokens', 'report.preview_count', 'report.download_count']} values={reportValues} definitions={definitionMap} /></section>
    </div> },
    { key: 'definitions', label: '指标目录', children: <div className="metric-tab-content">
      <section className="metric-toolbar"><Input.Search allowClear placeholder="指标编码、名称或说明" value={definitionKeyword} onChange={(event) => setDefinitionKeyword(event.target.value)} /><Select allowClear placeholder="指标主题" value={definitionTopic || undefined} options={[...new Set(definitions.map((item) => item.topic))].map((value) => ({ value, label: value }))} onChange={(value) => setDefinitionTopic(value || '')} /></section>
      <section className="metric-table-section"><Table rowKey="code" columns={definitionColumns} dataSource={visibleDefinitions} pagination={{ pageSize: 20, showSizeChanger: true, showTotal: (value) => `共 ${value} 个指标` }} scroll={{ x: 1320 }} /></section>
    </div> },
  ]

  return <main className="metric-center-page">
    <header className="metric-center-header">
      <div><div className="metric-center-title"><BarChartOutlined /><h1>指标中心</h1></div><p>审核管理与规则效能的统一统计口径</p></div>
      <Button icon={<ReloadOutlined />} loading={loading} onClick={() => { loadDashboard(); loadRules(); loadReferenceData() }}>刷新</Button>
    </header>
    <section className="metric-global-filters">
      <RangePicker allowClear={false} value={period} onChange={(value) => value?.[0] && value?.[1] && setPeriod([value[0], value[1]])} />
      <Select allowClear placeholder="登记流程" value={process || undefined} options={PROCESS_OPTIONS} onChange={(value) => { setProcess(value || ''); setRulePage(1) }} />
      <Select showSearch allowClear placeholder="申报机构" value={institution || undefined} options={(options?.institutions || []).map((value) => ({ value, label: value }))} onChange={(value) => { setInstitution(value || ''); setRulePage(1) }} />
      <Select showSearch allowClear placeholder="审查员" value={reviewer || undefined} options={(options?.reviewers || []).map((value) => ({ value, label: value }))} onChange={(value) => { setReviewer(value || ''); setRulePage(1) }} />
      <span className="metric-period-note">{PROCESS_LABELS[process as keyof typeof PROCESS_LABELS] || '全部流程'}</span>
    </section>
    {error && <Alert type="error" showIcon message={error} action={<Button size="small" onClick={loadDashboard}>重试</Button>} />}
    <Tabs className="metric-tabs" items={tabItems} />
  </main>
}
