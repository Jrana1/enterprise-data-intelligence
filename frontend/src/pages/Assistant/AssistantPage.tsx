import { PlannedFeature } from '../../components/PlannedFeature'

export function AssistantPage() {
  return (
    <PlannedFeature
      title="AI Assistant"
      description="Ask questions in natural language; requests are routed to the right department agents automatically."
      phase={3}
      planned={[
        'SQL, document (RAG), analytics and hybrid questions',
        'Answers with traceable evidence and citations',
        'Visibility of which agents produced the answer',
        'Dashboard-aware questions',
      ]}
    />
  )
}
