import type { ReactNode } from 'react'
import { useAuth } from 'react-oidc-context'
import { AppRoutes } from './AppRoutes'
import { useCurrentUser } from './hooks/useCurrentUser'
import { ApiError } from './services/apiClient'

function CenteredMessage({ children }: { children: ReactNode }) {
  return <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">{children}</div>
}

export default function App() {
  const auth = useAuth()
  const me = useCurrentUser()

  if (auth.isLoading) {
    return (
      <CenteredMessage>
        <p role="status">Loading…</p>
      </CenteredMessage>
    )
  }
  if (auth.error) {
    return (
      <CenteredMessage>
        <p role="alert">Sign-in failed. Please try again.</p>
      </CenteredMessage>
    )
  }
  if (!auth.isAuthenticated) {
    return (
      <CenteredMessage>
        <div className="space-y-4 text-center">
          <h1 className="text-2xl font-semibold text-slate-900">Enterprise Data Intelligence</h1>
          <button
            type="button"
            onClick={() => void auth.signinRedirect()}
            className="rounded bg-indigo-600 px-4 py-2 font-medium text-white hover:bg-indigo-700"
          >
            Sign in
          </button>
        </div>
      </CenteredMessage>
    )
  }
  if (me.isPending) {
    return (
      <CenteredMessage>
        <p role="status">Loading profile…</p>
      </CenteredMessage>
    )
  }
  if (me.isError) {
    const requestId = me.error instanceof ApiError ? me.error.requestId : null
    return (
      <CenteredMessage>
        <p role="alert">Could not load your profile.{requestId ? ` Reference: ${requestId}` : ''}</p>
      </CenteredMessage>
    )
  }
  return <AppRoutes user={me.data} onSignOut={() => void auth.signoutRedirect()} />
}
