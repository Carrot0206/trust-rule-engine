import { useState } from 'react'
import { Input, Modal } from 'antd'


function currentReviewer() {
  return sessionStorage.getItem('trust-reviewer-name')?.trim() || ''
}

export default function ReviewerIdentityModal({ onSaved }: { onSaved?: (name: string) => void }) {
  const [open, setOpen] = useState(() => !currentReviewer())
  const [name, setName] = useState(currentReviewer)
  const [error, setError] = useState('')

  function save() {
    const value = name.trim()
    if (!value) {
      setError('请输入审查员姓名')
      return
    }
    sessionStorage.setItem('trust-reviewer-name', value)
    setError('')
    setOpen(false)
    onSaved?.(value)
  }

  return (
    <Modal
      open={open}
      title="确认审查员身份"
      closable={false}
      maskClosable={false}
      cancelButtonProps={{ style: { display: 'none' } }}
      okText="进入工作台"
      onOk={save}
    >
      <p style={{ color: '#667085', fontSize: 13 }}>该姓名将写入问题处置、人工意见和正式报告留痕。</p>
      <Input
        value={name}
        status={error ? 'error' : undefined}
        placeholder="请输入姓名"
        onChange={(event) => setName(event.target.value)}
        onPressEnter={save}
      />
      {error && <div style={{ marginTop: 6, color: '#ff4d4f', fontSize: 12 }}>{error}</div>}
    </Modal>
  )
}
