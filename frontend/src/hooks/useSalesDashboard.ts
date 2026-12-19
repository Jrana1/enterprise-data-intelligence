import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useSession } from '../auth/session'
import { appConfig } from '../config'
import { apiGet } from '../services/apiClient'
import type { SalesDashboard, SalesFilterOptions, SalesFilters } from '../types/dashboards'

export function useSalesFilterOptions() {
  const { accessToken, userKey } = useSession()
  return useQuery({
    queryKey: ['sales', 'filters', userKey],
    queryFn: ({ signal }) =>
      apiGet<SalesFilterOptions>(
        appConfig.apiBaseUrl,
        '/api/v1/dashboards/sales/filters',
        accessToken,
        signal,
      ),
    staleTime: 10 * 60_000,
  })
}

/** Filtering happens server-side: every filter is part of the query key and the request. */
export function useSalesSummary(filters: SalesFilters) {
  const { accessToken, userKey } = useSession()
  return useQuery({
    queryKey: ['sales', 'summary', userKey, filters],
    queryFn: ({ signal }) =>
      apiGet<SalesDashboard>(appConfig.apiBaseUrl, '/api/v1/dashboards/sales/summary', accessToken, signal, {
        start_date: filters.startDate,
        end_date: filters.endDate,
        territory_id: filters.territoryId,
        category_id: filters.categoryId,
      }),
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  })
}
