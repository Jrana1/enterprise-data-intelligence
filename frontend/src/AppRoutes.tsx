import { lazy, Suspense, type ReactNode } from 'react'
import { Route, Routes } from 'react-router'
import { AppLayout } from './components/AppLayout'
import { RequirePermission } from './components/RequirePermission'
import { NAV_ITEMS } from './navigation'
import { AgentMonitoringPage } from './pages/AgentMonitoring/AgentMonitoringPage'
import { KnowledgeManagementPage } from './pages/KnowledgeManagement/KnowledgeManagementPage'
import { QueryHistoryPage } from './pages/QueryHistory/QueryHistoryPage'
import type { AuthMode } from './config'
import type { CurrentUser } from './types/api'

// Dashboards pull in the charting library, so they load on demand.
const OverviewPage = lazy(() =>
  import('./pages/Overview/OverviewPage').then((m) => ({ default: m.OverviewPage })),
)
const SalesPage = lazy(() => import('./pages/Sales/SalesPage').then((m) => ({ default: m.SalesPage })))
const HrPage = lazy(() => import('./pages/HR/HrPage').then((m) => ({ default: m.HrPage })))
const PurchasingPage = lazy(() =>
  import('./pages/Purchasing/PurchasingPage').then((m) => ({ default: m.PurchasingPage })),
)
// The assistant pulls in the Markdown renderer.
const AssistantPage = lazy(() =>
  import('./pages/Assistant/AssistantPage').then((m) => ({ default: m.AssistantPage })),
)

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
  authMode?: AuthMode
  onSignOut?: () => void
}

export function AppRoutes({ user, authMode = 'oidc', onSignOut }: Props) {
  return (
    <Routes>
      <Route element={<AppLayout user={user} authMode={authMode} onSignOut={onSignOut} />}>
        {NAV_ITEMS.map((item) => (
          <Route
            key={item.path}
            path={item.path}
            element={
              <RequirePermission granted={user.permissions} anyOf={item.anyOf}>
                <Suspense
                  fallback={
                    <p role="status" className="text-sm text-slate-500">
                      Loading…
                    </p>
                  }
                >
                  {PAGES[item.path]}
                </Suspense>
              </RequirePermission>
            }
          />
        ))}
        <Route path="*" element={<p className="text-slate-700">Page not found.</p>} />
      </Route>
    </Routes>
  )
}
