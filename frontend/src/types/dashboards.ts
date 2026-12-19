// Mirrors backend/app/dashboards/{common,sales,hr,purchasing}.py and app/analytics/overview.py.

export interface DateRange {
  start: string
  end: string
}

export type KpiUnit = 'USD' | 'count' | 'years' | 'percent'

export interface Kpi {
  id: string
  label: string
  value: number
  previous_value: number | null
  unit: KpiUnit
  definition: string
  /** true/false: whether an increase is favourable. null: neutral, the change is not judged. */
  higher_is_better: boolean | null
}

export interface TrendPoint {
  /** "YYYY-MM" for monthly series, "YYYY" for yearly series. */
  period: string
  value: number
}

export type DepartmentCode = 'SALES' | 'HR' | 'PURCHASING'

export interface DepartmentOverview {
  department: DepartmentCode
  title: string
  period: DateRange | null
  kpis: Kpi[]
  trend: TrendPoint[]
  trend_label: string
  trend_unit: KpiUnit
}

export interface OverviewDashboard {
  departments: DepartmentOverview[]
  /** Readable departments whose data could not be loaded right now. */
  unavailable_departments: DepartmentCode[]
  comparison: {
    period: DateRange
    points: { month: string; sales_revenue: number; purchasing_spend: number }[]
    note: string
  } | null
  comparison_unavailable_reason: 'not_permitted' | 'not_applicable' | 'unavailable' | null
  data_source: string
  generated_at: string
}

// --- Sales -------------------------------------------------------------------------------------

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

// --- Purchasing --------------------------------------------------------------------------------

export interface PurchasingDashboard {
  period: DateRange
  previous_period: DateRange
  filters: { vendor_id: number | null; category_id: number | null }
  currency: string
  kpis: Kpi[]
  monthly: { month: string; spend: number; orders: number }[]
  top_vendors: { vendor_id: number; vendor: string; spend: number; orders: number }[]
  by_category: { category_id: number | null; category: string; spend: number; units: number }[]
  by_ship_method: { ship_method: string; spend: number; orders: number }[]
  by_status: {
    status: 'Pending' | 'Approved' | 'Rejected' | 'Complete' | 'Unknown'
    orders: number
    value: number
  }[]
  data_source: string
  generated_at: string
}

export interface PurchasingFilterOptions {
  vendors: { id: number; name: string }[]
  categories: { id: number; name: string }[]
  data_start: string
  data_end: string
  data_source: string
}

export interface PurchasingFilters {
  startDate: string | null
  endDate: string | null
  vendorId: number | null
  categoryId: number | null
}

// --- Human Resources ---------------------------------------------------------------------------

export interface HrDashboard {
  as_of: string
  department_id: number | null
  kpis: Kpi[]
  by_department: {
    department_id: number
    department: string
    department_group: string
    headcount: number
    average_tenure_years: number
  }[]
  by_group: { department_group: string; headcount: number }[]
  hires_by_year: { year: number; hires: number }[]
  by_shift: { shift: string; headcount: number }[]
  /** Only present for principals with hr:sensitive:read. */
  sensitive: {
    min_group_size: number
    pay_by_department: {
      department_id: number
      department: string
      headcount: number
      average_hourly_rate: number | null
      suppressed: boolean
    }[]
    gender_split: { gender: string; headcount: number }[]
    gender_suppressed: boolean
  } | null
  sensitive_access: boolean
  data_source: string
  generated_at: string
}

export interface HrFilterOptions {
  departments: { id: number; name: string; department_group: string }[]
  as_of: string
  data_source: string
}
