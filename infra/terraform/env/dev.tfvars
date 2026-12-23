env      = "dev"
location = "polandcentral"
# Azure for Students: the allowed-regions policy plus SQL provisioning limits leave
# belgiumcentral/spaincentral for Azure SQL (polandcentral is restricted for SQL).
sql_location = "belgiumcentral"

# Microsoft Entra ID (identifiers, not secrets)
entra_tenant_id     = "3aa29a88-98e4-474a-be15-b2735a219a04"
entra_api_client_id = "662835bf-519e-436a-9b48-ae610ccdc51f"

# Agentic RAG. Basic search (15 GB, semantic ranker on the free semantic plan).
# Document Intelligence: Azure for Students cannot use F0 (SpecialFeatureOrQuotaIdRequired) and,
# among the allowed regions, offers it only in switzerlandnorth/norwayeast. S0 bills per page;
# ingestion still sends only pages 1-2 per document (EDI_DOCUMENT_INTELLIGENCE__MAX_PAGES=2,
# __MAX_REQUEST_BYTES=4194304) and Docling the rest, which keeps the page count small.
search_sku                     = "basic"
document_intelligence_sku      = "S0"
document_intelligence_location = "switzerlandnorth"
