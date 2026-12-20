export type AuthMode = 'oidc' | 'dev'

function readEnv(name: keyof ImportMetaEnv): string | undefined {
  const value = import.meta.env[name]
  return typeof value === 'string' && value ? value : undefined
}

function required(name: keyof ImportMetaEnv): string {
  const value = readEnv(name)
  if (!value) {
    throw new Error(`Missing required environment variable ${name}`)
  }
  return value
}

/**
 * Local development sign-in (no identity provider) is only possible on the Vite dev server:
 * production builds always use OIDC, whatever VITE_AUTH_MODE says. The backend enforces the same
 * rule independently (local environment + loopback client only).
 */
export function resolveAuthMode(requested: string | undefined, isDevServer: boolean): AuthMode {
  return isDevServer && requested === 'dev' ? 'dev' : 'oidc'
}

const authMode = resolveAuthMode(readEnv('VITE_AUTH_MODE'), import.meta.env.DEV)

export const appConfig = {
  apiBaseUrl: required('VITE_API_BASE_URL').replace(/\/$/, ''),
  authMode,
  oidcAuthority: authMode === 'oidc' ? required('VITE_OIDC_AUTHORITY') : '',
  oidcClientId: authMode === 'oidc' ? required('VITE_OIDC_CLIENT_ID') : '',
  // Must include the API scope for providers such as Microsoft Entra ID, otherwise the access token
  // is issued for another audience and the API rejects it. Keycloak works with the default.
  oidcScope: readEnv('VITE_OIDC_SCOPE') ?? 'openid profile email',
} as const
