import { PlannedFeature } from '../../components/PlannedFeature'

export function HrPage() {
  return (
    <PlannedFeature
      title="HR Dashboard"
      description="Workforce analytics without exposing personal information."
      phase={7}
      planned={[
        'Employee count and employees by department',
        'Hiring trends and average tenure',
        'Department distribution',
        'Sensitive fields restricted to authorized HR roles',
      ]}
    />
  )
}
