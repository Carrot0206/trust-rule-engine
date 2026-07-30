import { useEffect, useState } from 'react'
import {
  BarsOutlined,
  BarChartOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FolderOpenOutlined,
  ProfileOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
} from '@ant-design/icons'
import RuleLibraryPage from './pages/RuleLibraryPage'
import ReviewWorkspacePage from './pages/ReviewWorkspacePage'
import TaskCenterPage from './pages/TaskCenterPage'
import ReportCenterPage from './pages/ReportCenterPage'
import MetricCenterPage from './pages/MetricCenterPage'
import ReportTemplatePage from './pages/ReportTemplatePage'
import './app.css'


type ManagementPage = 'rule-library' | 'tasks' | 'review' | 'reports' | 'metrics' | 'templates'

function normalizeLegacyReportPath() {
  const legacyPrefix = '/rule-library/reports'
  if (window.location.pathname.startsWith(legacyPrefix)) {
    window.history.replaceState(
      {},
      '',
      `/review-center/reports${window.location.pathname.slice(legacyPrefix.length)}${window.location.search}${window.location.hash}`,
    )
  }
}

normalizeLegacyReportPath()

function pageFromPath(): ManagementPage {
  if (window.location.pathname.includes('/templates')) return 'templates'
  if (window.location.pathname.includes('/reports')) return 'reports'
  if (window.location.pathname.includes('/metrics')) return 'metrics'
  if (window.location.pathname.includes('/tasks')) return 'tasks'
  if (window.location.pathname.includes('/review')) return 'review'
  return 'rule-library'
}

export default function App() {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [page, setPage] = useState<ManagementPage>(pageFromPath)

  useEffect(() => {
    const handlePopState = () => setPage(pageFromPath())
    window.addEventListener('popstate', handlePopState)
    return () => window.removeEventListener('popstate', handlePopState)
  }, [])

  function navigate(event: React.MouseEvent<HTMLAnchorElement>, nextPage: ManagementPage, path: string) {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    window.history.pushState({}, '', path)
    setPage(nextPage)
  }

  return (
    <div className={`management-shell${sidebarCollapsed ? ' sidebar-collapsed' : ''}`}>
      <aside className="management-sidebar" aria-label="管理中台主导航">
        <div className="management-sidebar-brand">
          <div className="management-sidebar-logo" aria-hidden="true">信</div>
          <div className="management-sidebar-title">信托登记审查管理中台</div>
        </div>

        <button
          type="button"
          className="management-sidebar-toggle"
          aria-label={sidebarCollapsed ? '展开侧栏' : '收起侧栏'}
          aria-expanded={!sidebarCollapsed}
          onClick={() => setSidebarCollapsed((collapsed) => !collapsed)}
        >
          {sidebarCollapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
        </button>

        <nav className="management-sidebar-nav">
          <a
            className={`management-sidebar-link${page === 'templates' ? ' active' : ''}`}
            href="/review-center/templates"
            aria-current={page === 'templates' ? 'page' : undefined}
            title={sidebarCollapsed ? '报告模板管理' : undefined}
            onClick={(event) => navigate(event, 'templates', '/review-center/templates')}
          >
            <ProfileOutlined />
            <span>报告模板管理</span>
          </a>
          <a
            className={`management-sidebar-link${page === 'reports' ? ' active' : ''}`}
            href="/review-center/reports"
            aria-current={page === 'reports' ? 'page' : undefined}
            title={sidebarCollapsed ? '报告中心' : undefined}
            onClick={(event) => navigate(event, 'reports', '/review-center/reports')}
          >
            <FolderOpenOutlined />
            <span>报告中心</span>
          </a>
          <a
            className={`management-sidebar-link${page === 'metrics' ? ' active' : ''}`}
            href="/review-center/metrics"
            aria-current={page === 'metrics' ? 'page' : undefined}
            title={sidebarCollapsed ? '指标中心' : undefined}
            onClick={(event) => navigate(event, 'metrics', '/review-center/metrics')}
          >
            <BarChartOutlined />
            <span>指标中心</span>
          </a>
          <a
            className={`management-sidebar-link${page === 'rule-library' ? ' active' : ''}`}
            href="/rule-library/"
            aria-current={page === 'rule-library' ? 'page' : undefined}
            title={sidebarCollapsed ? '信托规则库' : undefined}
            onClick={(event) => navigate(event, 'rule-library', '/rule-library/')}
          >
            <FileTextOutlined />
            <span>信托规则库</span>
          </a>
          <a
            className={`management-sidebar-link${page === 'tasks' ? ' active' : ''}`}
            href="/rule-library/tasks"
            aria-current={page === 'tasks' ? 'page' : undefined}
            title={sidebarCollapsed ? '审核任务中心' : undefined}
            onClick={(event) => navigate(event, 'tasks', '/rule-library/tasks')}
          >
            <BarsOutlined />
            <span>审核任务中心</span>
          </a>
          <a
            className={`management-sidebar-link${page === 'review' ? ' active' : ''}`}
            href="/rule-library/review"
            aria-current={page === 'review' ? 'page' : undefined}
            title={sidebarCollapsed ? '信托产品登记审核' : undefined}
            onClick={(event) => navigate(event, 'review', '/rule-library/review')}
          >
            <FileSearchOutlined />
            <span>信托产品登记审核</span>
          </a>
        </nav>
      </aside>

      <div className="management-content">
        {page === 'rule-library' && <RuleLibraryPage />}
        {page === 'tasks' && <TaskCenterPage />}
        {page === 'reports' && <ReportCenterPage />}
        {page === 'metrics' && <MetricCenterPage />}
        {page === 'templates' && <ReportTemplatePage />}
        {page === 'review' && <ReviewWorkspacePage />}
      </div>
    </div>
  )
}
