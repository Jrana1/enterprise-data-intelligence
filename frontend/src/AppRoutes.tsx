import type { ReactNode } from 'react'
import { Route, Routes } from 'react-router'
import { AppLayout } from './components/AppLayout'
import { RequirePermission } from './components/RequirePermission'
import { NAV_ITEMS } from './navigation'
import { AgentMonitoringPage } from './pages/AgentMonitoring/AgentMonitoringPage'
import { AssistantPage } from './pages/Assistant/AssistantPage'
import { HrPage } from './pages/HR/HrPage'
import { KnowledgeManagementPage } from './pages/KnowledgeManagement/KnowledgeManagementPage'
import { OverviewPage } from './pages/Overview/OverviewPage'
import { PurchasingPage } from './pages/Purchasing/PurchasingPage'
import { QueryHistoryPage } from './pages/QueryHistory/QueryHistoryPage'
import { SalesPage } from './pages/Sales/SalesPage'
import type { CurrentUser } from './types/api'

const PAGES: Record<string, ReactNode> = {
  '/': <OverviewPage />,
  '/sales': <SalesPage />,
  '/hr': <HrPage />,
  '/purchasing': <PurchasingPage />,
  '/assistant': <AssistantPage />,
  '/knowledge': <KnowledgeManagementPage />,
  '/history': <QueryHistoryPage />,
  '/monitoring': <AgentMonitoringPage />,
}

interface Props {
  user: CurrentUser
  onSignOut: () => void
}

export function AppRoutes({ user, onSignOut }: Props) {
  return (
    <Routes>
      <Route element={<AppLayout user={user} onSignOut={onSignOut} />}>
        {NAV_ITEMS.map((item) => (
          <Route
            key={item.path}
            path={item.path}
            element={
              <RequirePermission granted={user.permissions} anyOf={item.anyOf}>
                {PAGES[item.path]}
              </RequirePermission>
            }
          />
        ))}
        <Route path="*" element={<p className="text-slate-700">Page not found.</p>} />
      </Route>
    </Routes>
  )
}
