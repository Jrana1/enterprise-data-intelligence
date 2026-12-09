import { PlannedFeature } from '../../components/PlannedFeature'

export function SalesPage() {
  return (
    <PlannedFeature
      title="Sales Dashboard"
      description="Sales analytics computed from AdventureWorks data."
      phase={2}
      planned={[
        'Total revenue, order volume and average order value',
        'Monthly revenue trends, top products, top customers',
        'Revenue by territory',
        'Filters: date range, product category, territory, customer segment',
      ]}
    />
  )
}
