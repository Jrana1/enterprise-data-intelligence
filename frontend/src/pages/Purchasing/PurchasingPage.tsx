import { PlannedFeature } from '../../components/PlannedFeature'

export function PurchasingPage() {
  return (
    <PlannedFeature
      title="Purchasing Dashboard"
      description="Procurement analytics computed from AdventureWorks data."
      phase={7}
      planned={[
        'Total purchasing expenditure and purchasing trends',
        'Top vendors and supplier distribution',
        'Purchase order volume',
        'Purchasing by product category',
      ]}
    />
  )
}
