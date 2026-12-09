import { PlannedFeature } from '../../components/PlannedFeature'

export function KnowledgeManagementPage() {
  return (
    <PlannedFeature
      title="Knowledge Management"
      description="Manage departmental documents used for retrieval."
      phase={5}
      planned={[
        'Upload PDF, DOCX, TXT and Markdown documents',
        'Assign documents to departments and access levels',
        'View, update and delete indexed documents',
        'Inspect ingestion status',
      ]}
    />
  )
}
