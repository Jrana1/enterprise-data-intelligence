import type { ReactNode } from 'react'
import { useAuth } from 'react-oidc-context'
import { AppRoutes } from './AppRoutes'
import { SessionContext } from './auth/session'
import { BrandMark } from './components/BrandMark'
import { appConfig } from './config'
import { useCurrentUser } from './hooks/useCurrentUser'
import { ApiError } from './services/apiClient'

function SplashScreen({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-slate-950 via-slate-900 to-blue-950 p-6">
      <div className="w-full max-w-sm rounded-2xl bg-white p-8 text-center shadow-2xl ring-1 ring-black/5">
        <BrandMark className="mx-auto h-12 w-12" />
        <p className="mt-4 text-xs font-semibold tracking-[0.2em] text-blue-700 uppercase">
          AdventureWorks Cycles
        </p>
        <div className="mt-2">{children}</div>
      </div>
    </div>
  )
}

function ProfileGate({ onSignOut }: { onSignOut?: () => void }) {
  const me = useCurrentUser()
  if (me.isPending) {
    return (
      <SplashScreen>
        <p role="status" className="text-sm text-slate-600">
          Loading your workspace…
        </p>
      </SplashScreen>
    )
  }
  if (me.isError) {
    const requestId = me.error instanceof ApiError ? me.error.requestId : null
    return (
      <SplashScreen>
        <p role="alert" className="text-sm text-slate-700">
          Could not load your profile.{requestId ? ` Reference: ${requestId}` : ''}
        </p>
      </SplashScreen>
    )
  }
  return <AppRoutes user={me.data} onSignOut={onSignOut} authMode={appConfig.authMode} />
}

function OidcApp() {
  const auth = useAuth()

  if (auth.isLoading) {
    return (
      <SplashScreen>
        <p role="status" className="text-sm text-slate-600">
          Loading…
        </p>
      </SplashScreen>
    )
  }
  if (auth.error) {
    return (
      <SplashScreen>
        <p role="alert" className="text-sm text-slate-700">
          Sign-in failed. Please try again.
        </p>
      </SplashScreen>
    )
  }
  if (!auth.isAuthenticated) {
    return (
      <SplashScreen>
        <h1 className="text-xl font-semibold text-slate-900">Enterprise Data Intelligence</h1>
        <p className="mt-2 text-sm text-slate-600">Sign in with your corporate account to continue.</p>
        <button
          type="button"
          onClick={() => void auth.signinRedirect()}
          className="mt-6 w-full rounded-lg bg-blue-700 px-4 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700"
        >
          Sign in
        </button>
      </SplashScreen>
    )
  }
  return (
    <SessionContext
      value={{
        mode: 'oidc',
        accessToken: auth.user?.access_token ?? null,
        userKey: auth.user?.profile.sub ?? 'anonymous',
      }}
    >
      <ProfileGate onSignOut={() => void auth.signoutRedirect()} />
    </SessionContext>
  )
}

function DevApp() {
  return (
    <SessionContext value={{ mode: 'dev', accessToken: null, userKey: 'local-dev-user' }}>
      <ProfileGate />
    </SessionContext>
  )
}

export default function App() {
  return appConfig.authMode === 'dev' ? <DevApp /> : <OidcApp />
}
