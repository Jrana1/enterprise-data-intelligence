function required(name: keyof ImportMetaEnv): string {
  const value = import.meta.env[name]
  if (!value) {
    throw new Error(`Missing required environment variable ${name}`)
  }
  return value
}

export const appConfig = {
  apiBaseUrl: required('VITE_API_BASE_URL').replace(/\/$/, ''),
  oidcAuthority: required('VITE_OIDC_AUTHORITY'),
  oidcClientId: required('VITE_OIDC_CLIENT_ID'),
} as const
