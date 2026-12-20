import { createContext, useContext } from 'react'
import type { AuthMode } from '../config'

export interface Session {
  mode: AuthMode
  /** Bearer token for API calls; null in local development sign-in mode. */
  accessToken: string | null
  /** Stable identity used to scope cached server state per user. */
  userKey: string
}

export const SessionContext = createContext<Session | null>(null)

export function useSession(): Session {
  const session = useContext(SessionContext)
  if (!session) throw new Error('useSession must be used inside a SessionContext provider')
  return session
}
