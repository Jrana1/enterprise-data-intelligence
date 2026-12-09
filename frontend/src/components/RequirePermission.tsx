import type { ReactNode } from 'react'
import { hasAny } from '../navigation'
import type { Permission } from '../types/api'

interface Props {
  granted: readonly Permission[]
  anyOf: readonly Permission[]
  children: ReactNode
}

export function RequirePermission({ granted, anyOf, children }: Props) {
  if (!hasAny(granted, anyOf)) {
    return (
      <section role="alert" className="rounded-lg border border-amber-300 bg-amber-50 p-6 text-amber-900">
        <h1 className="text-lg font-semibold">Access restricted</h1>
        <p className="mt-1 text-sm">Your account does not have permission to view this page.</p>
      </section>
    )
  }
  return <>{children}</>
}
