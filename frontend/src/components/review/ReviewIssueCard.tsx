import { forwardRef, useEffect, useState } from 'react'
import { Button, Input, Radio, Tag } from 'antd'
import { DownOutlined, FileTextOutlined } from '@ant-design/icons'
import type { DispositionStatus, IssueDisposition, ReviewIssue } from '../../types'


function riskClass(level: string) {
  if (level === '高风险') return 'high'
  if (level === '中风险') return 'mid'
  return 'low'
}

function methodLabel(issue: ReviewIssue) {
  if (issue.execution_method === 'script') return '脚本'
  if (issue.execution_method === 'ai_fallback') return 'AI兜底'
  return 'AI'
}

interface Props {
  issue: ReviewIssue
  selected?: boolean
  forceOpen?: boolean
  openSignal?: number
  onSelect?: (issue: ReviewIssue) => void
  disposition?: IssueDisposition
  readOnly?: boolean
  onSaveDisposition?: (status: DispositionStatus, comment: string, expectedVersion: number) => Promise<void>
}

const ReviewIssueCard = forwardRef<HTMLElement, Props>(function ReviewIssueCard(
  { issue, selected, forceOpen, openSignal = 0, onSelect, disposition, readOnly, onSaveDisposition },
  ref,
) {
  const [open, setOpen] = useState(false)
  const [dispositionStatus, setDispositionStatus] = useState<DispositionStatus | undefined>(disposition?.status)
  const [dispositionComment, setDispositionComment] = useState(disposition?.comment || '')
  const [saving, setSaving] = useState(false)
  const risk = riskClass(issue.risk_level)
  const bases = issue.rule_bases?.length ? issue.rule_bases : [issue.rule_basis]

  useEffect(() => {
    if (forceOpen) setOpen(true)
  }, [forceOpen, openSignal])

  useEffect(() => {
    setDispositionStatus(disposition?.status)
    setDispositionComment(disposition?.comment || '')
  }, [disposition])

  async function saveDisposition() {
    if (!dispositionStatus || !onSaveDisposition) return
    setSaving(true)
    try {
      await onSaveDisposition(dispositionStatus, dispositionComment.trim(), disposition?.version || 0)
    } finally {
      setSaving(false)
    }
  }

  return (
    <article ref={ref} className={`review-issue-card ${risk}${selected ? ' selected' : ''}`}>
      <button
        type="button"
        className="review-issue-head"
        aria-expanded={open}
        onClick={() => {
          onSelect?.(issue)
          setOpen((value) => !value)
        }}
      >
        <span className="review-issue-title">{issue.issue_summary}</span>
        <span className={`method-tag ${issue.execution_method === 'script' ? 'script' : 'ai'}`}>
          {methodLabel(issue)}
        </span>
        <span className={`risk-tag ${risk}`}>{issue.risk_level}</span>
        {disposition && <Tag color="processing">已处置</Tag>}
        <DownOutlined className={`review-issue-chevron${open ? ' open' : ''}`} />
      </button>

      {open && (
        <div className="review-issue-body">
          <section className="review-issue-section">
            <h4>问题点位</h4>
            {issue.issue_location.length === 0 ? (
              <div className="review-issue-content">
                <p>{issue.issue_summary}</p>
                <span className="review-muted">未定位到具体字段</span>
              </div>
            ) : (
              issue.issue_location.map((location, index) => (
                <div className="review-issue-content" key={`${location.location}-${index}`}>
                  <div className="review-location-material">
                    <FileTextOutlined />
                    {location.material_name || '未标明材料'}
                  </div>
                  <div>路径：<code>{location.location || '未定位'}</code></div>
                  <div>取值：<code className="problem-value">{location.value || '空'}</code></div>
                  <div className="review-issue-reason">原因：{issue.issue_summary}</div>
                </div>
              ))
            )}
          </section>

          {issue.formula_comparison && (
            <section className="review-issue-section">
              <h4>公式比对明细</h4>
              <div className="review-issue-content">
                <div>计算公式：<code>{issue.formula_comparison.expression}</code></div>
                {issue.formula_comparison.operands.map((operand, index) => (
                  <div key={`${operand.location}-${index}`}>参与字段：<code>{operand.location}</code> = <code className="problem-value">{operand.value || '空'}</code></div>
                ))}
                {issue.formula_comparison.expected_field && <div>原始填报值：<code>{issue.formula_comparison.expected_field}</code> = <code className="problem-value">{issue.formula_comparison.expected_value || '空'}</code></div>}
                <div>公式计算结果：<code className="problem-value">{issue.formula_comparison.computed_value}</code></div>
                {issue.formula_comparison.difference && <div>差异：<code className="problem-value">{issue.formula_comparison.difference}</code>{issue.formula_comparison.tolerance && `（允许偏差：${issue.formula_comparison.tolerance}）`}</div>}
              </div>
            </section>
          )}

          <section className="review-issue-section">
            <h4>规则依据</h4>
            {bases.map((basis, index) => (
              <div className="review-issue-content basis" key={`${basis.basis_file}-${index}`}>
                {basis.basis_file && <strong>《{basis.basis_file}》</strong>}
                {basis.basis_file && basis.rule_text ? '：' : ''}
                {basis.rule_text || '规则库未提供详细依据文本'}
              </div>
            ))}
          </section>

          <section className="review-issue-section">
            <h4>整改建议</h4>
            <div className="review-issue-content suggestion">
              {issue.suggestion || '请根据规则要求核对并修正。'}
            </div>
          </section>

          <section className="review-issue-section review-disposition-section">
            <h4>人工处置</h4>
            <Radio.Group
              block
              optionType="button"
              buttonStyle="solid"
              disabled={readOnly}
              value={dispositionStatus}
              onChange={(event) => setDispositionStatus(event.target.value)}
              options={[
                { label: '采纳', value: 'adopted' },
                { label: '忽略', value: 'ignored' },
                { label: '误报', value: 'false_positive' },
              ]}
            />
            <Input.TextArea
              disabled={readOnly}
              value={dispositionComment}
              placeholder="处置意见（可选）"
              autoSize={{ minRows: 2, maxRows: 5 }}
              onChange={(event) => setDispositionComment(event.target.value)}
            />
            {readOnly ? (
              <div className="review-disposition-meta">{disposition?.reviewer || '-'} · 版本 {disposition?.version || '-'}</div>
            ) : (
              <Button type="primary" size="small" block loading={saving} disabled={!dispositionStatus} onClick={saveDisposition}>
                {disposition ? '更新处置' : '保存处置'}
              </Button>
            )}
          </section>
        </div>
      )}
    </article>
  )
})

export default ReviewIssueCard
