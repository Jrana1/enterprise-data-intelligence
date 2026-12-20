/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL: string
  readonly VITE_OIDC_AUTHORITY?: string
  readonly VITE_OIDC_CLIENT_ID?: string
  /** Space-separated OIDC scopes; include the API scope for Entra ID (api://<api-app-id>/access). */
  readonly VITE_OIDC_SCOPE?: string
  /** 'dev' enables token-less local sign-in on the Vite dev server only. */
  readonly VITE_AUTH_MODE?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
