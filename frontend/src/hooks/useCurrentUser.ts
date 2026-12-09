import { useQuery } from '@tanstack/react-query'
import { useAuth } from 'react-oidc-context'
import { appConfig } from '../config'
import { apiGet } from '../services/apiClient'
import type { CurrentUser } from '../types/api'

export function useCurrentUser() {
  const auth = useAuth()
  const token = auth.user?.access_token
  return useQuery({
    queryKey: ['me', auth.user?.profile.sub],
    queryFn: ({ signal }) => apiGet<CurrentUser>(appConfig.apiBaseUrl, '/api/v1/me', token!, signal),
    enabled: Boolean(token),
    staleTime: 60_000,
  })
}
