import { useQuery } from '@tanstack/react-query'
import { useSession } from '../auth/session'
import { appConfig } from '../config'
import { apiGet } from '../services/apiClient'
import type { CurrentUser } from '../types/api'

export function useCurrentUser() {
  const { mode, accessToken, userKey } = useSession()
  return useQuery({
    queryKey: ['me', userKey],
    queryFn: ({ signal }) => apiGet<CurrentUser>(appConfig.apiBaseUrl, '/api/v1/me', accessToken, signal),
    enabled: mode === 'dev' || Boolean(accessToken),
    staleTime: 60_000,
  })
}
