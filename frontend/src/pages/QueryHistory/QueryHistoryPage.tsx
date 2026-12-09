import { PlannedFeature } from '../../components/PlannedFeature'

export function QueryHistoryPage() {
  return (
    <PlannedFeature
      title="Query History"
      description="Your previous questions, generated SQL and results."
      phase={3}
      planned={['Question, route and capability', 'Validated SQL and execution outcome', 'Result summaries']}
    />
  )
}
