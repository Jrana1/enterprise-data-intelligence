import { PlannedFeature } from '../../components/PlannedFeature'

export function AgentMonitoringPage() {
  return (
    <PlannedFeature
      title="Agent Monitoring"
      description="Operational view of routing and agent execution."
      phase={9}
      planned={[
        'Selected department and capability',
        'Agents invoked and execution durations',
        'SQL validation outcome and retrieval information',
        'Errors and trace identifiers (no prompts, credentials or internal reasoning)',
      ]}
    />
  )
}
