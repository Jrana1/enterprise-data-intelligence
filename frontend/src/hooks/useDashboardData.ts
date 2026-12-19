import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useSession } from '../auth/session'
import { appConfig } from '../config'
import { apiGet, type QueryParams } from '../services/apiClient'
import type {
  HrDashboard,
  HrFilterOptions,
  OverviewDashboard,
  PurchasingDashboard,
  PurchasingFilterOptions,
  PurchasingFilters,
  SalesDashboard,
  SalesFilterOptions,
  SalesFilters,
} from '../types/dashboards'

const BASE = '/api/v1/dashboards'

/**
 * Server state for a dashboard endpoint. Filtering happens server-side: every parameter is part of
 * the query key and of the request. Previous data stays visible while a new filter loads.
 */
function useDashboardQuery<T>(name: string, path: string, params?: QueryParams, staleTime = 60_000) {
  const { accessToken, userKey } = useSession()
  return useQuery({
    queryKey: ['dashboard', name, userKey, params ?? {}],
    queryFn: ({ signal }) => apiGet<T>(appConfig.apiBaseUrl, `${BASE}${path}`, accessToken, signal, params),
    placeholderData: keepPreviousData,
    staleTime,
  })
}

const OPTIONS_STALE_TIME = 10 * 60_000

export const useOverview = () => useDashboardQuery<OverviewDashboard>('overview', '/overview')

export const useSalesFilterOptions = () =>
  useDashboardQuery<SalesFilterOptions>('sales-filters', '/sales/filters', undefined, OPTIONS_STALE_TIME)

export const useSalesSummary = (filters: SalesFilters) =>
  useDashboardQuery<SalesDashboard>('sales', '/sales/summary', {
    start_date: filters.startDate,
    end_date: filters.endDate,
    territory_id: filters.territoryId,
    category_id: filters.categoryId,
  })

export const usePurchasingFilterOptions = () =>
  useDashboardQuery<PurchasingFilterOptions>(
    'purchasing-filters',
    '/purchasing/filters',
    undefined,
    OPTIONS_STALE_TIME,
  )

export const usePurchasingSummary = (filters: PurchasingFilters) =>
  useDashboardQuery<PurchasingDashboard>('purchasing', '/purchasing/summary', {
    start_date: filters.startDate,
    end_date: filters.endDate,
    vendor_id: filters.vendorId,
    category_id: filters.categoryId,
  })

export const useHrFilterOptions = () =>
  useDashboardQuery<HrFilterOptions>('hr-filters', '/hr/filters', undefined, OPTIONS_STALE_TIME)

export const useHrSummary = (departmentId: number | null) =>
  useDashboardQuery<HrDashboard>('hr', '/hr/summary', { department_id: departmentId })
