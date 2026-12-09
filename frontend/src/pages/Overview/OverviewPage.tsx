import { PlannedFeature } from '../../components/PlannedFeature'

export function OverviewPage() {
  return (
    <PlannedFeature
      title="Overview Dashboard"
      description="Enterprise KPIs and summaries for the departments you are authorized to access."
      phase={7}
      planned={[
        'Total sales revenue, purchasing expenditure and employee count (authorized KPIs only)',
        'Sales and purchasing trends',
        'Department distribution',
        'Documented calculation definition for every KPI',
      ]}
    />
  )
}
