// Mirrors backend/app/dashboards/sales.py response models.

export interface DateRange {
  start: string
  end: string
}

export type KpiId = 'revenue' | 'orders' | 'average_order_value' | 'units' | 'customers'

export interface Kpi {
  id: KpiId
  label: string
  value: number
  previous_value: number | null
  unit: 'USD' | 'count'
  definition: string
}

export interface MonthlySales {
  month: string
  revenue: number
  orders: number
}

export interface TerritorySales {
  territory_id: number
  territory: string
  territory_group: string
  revenue: number
  orders: number
}

export interface CategorySales {
  category_id: number | null
  category: string
  revenue: number
  units: number
}

export interface ChannelSales {
  channel: 'Online' | 'Reseller'
  revenue: number
  orders: number
}

export interface ProductSales {
  product_id: number
  product: string
  category: string
  revenue: number
  units: number
}

export interface SalesDashboard {
  period: DateRange
  previous_period: DateRange
  filters: { territory_id: number | null; category_id: number | null }
  currency: string
  kpis: Kpi[]
  monthly: MonthlySales[]
  by_territory: TerritorySales[]
  by_category: CategorySales[]
  by_channel: ChannelSales[]
  top_products: ProductSales[]
  data_source: string
  generated_at: string
}

export interface SalesFilterOptions {
  territories: { id: number; name: string; territory_group: string }[]
  categories: { id: number; name: string }[]
  data_start: string
  data_end: string
  data_source: string
}

/** Filters as held in the URL. Dates are ISO yyyy-mm-dd; absent = server default (last 12 months). */
export interface SalesFilters {
  startDate: string | null
  endDate: string | null
  territoryId: number | null
  categoryId: number | null
}
