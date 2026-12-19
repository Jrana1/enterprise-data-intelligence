import type { ReactNode } from 'react'
import { AuthProvider } from 'react-oidc-context'
import { appConfig } from '../config'

const oidcConfig = {
  authority: appConfig.oidcAuthority,
  client_id: appConfig.oidcClientId,
  redirect_uri: window.location.origin,
  post_logout_redirect_uri: window.location.origin,
  scope: 'openid profile email',
  onSigninCallback: () => {
    window.history.replaceState({}, document.title, window.location.pathname)
  },
}

/** Wraps the app in the OIDC provider, except in local development sign-in mode. */
export function AuthBoundary({ children }: { children: ReactNode }) {
  return appConfig.authMode === 'oidc' ? <AuthProvider {...oidcConfig}>{children}</AuthProvider> : children
}
