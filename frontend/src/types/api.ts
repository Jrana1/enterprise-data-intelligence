export type Permission =
  | 'sales:read'
  | 'hr:read'
  | 'hr:sensitive:read'
  | 'purchasing:read'
  | 'analytics:cross_department'
  | 'knowledge:manage'
  | 'monitoring:read'
  | 'sql:view'

export type Department = 'SALES' | 'HR' | 'PURCHASING'

export interface CurrentUser {
  subject: string
  username: string | null
  roles: string[]
  permissions: Permission[]
  departments: Department[]
}

export interface ApiErrorBody {
  error: { code: string; message: string; request_id: string | null }
}
