import { useQuery } from '@tanstack/react-query'
import { useSession } from '../auth/session'
import { appConfig } from '../config'
import { apiGet } from '../services/apiClient'
import type { AssistantUsage } from '../types/assistant'

/** Today's assistant usage of the signed-in user; `refresh` changes after each answer. */
export function useAssistantUsage(refresh: number) {
  const { mode, accessToken, userKey } = useSession()
  return useQuery({
    queryKey: ['assistant', 'usage', userKey, refresh],
    queryFn: ({ signal }) =>
      apiGet<AssistantUsage>(appConfig.apiBaseUrl, '/api/v1/assistant/usage', accessToken, signal),
    enabled: mode === 'dev' || Boolean(accessToken),
    placeholderData: (previous) => previous,
  })
}
