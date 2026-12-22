# Agentic RAG: Azure AI Search (vector + keyword index with department/permission filters) and
# Azure AI Document Intelligence (layout extraction for ingestion).
#
# Runtime least privilege: the backend's managed identity can only READ the search index. Writing
# the index and calling Document Intelligence happen during ingestion (run by an operator or a
# pipeline with its own credentials), never from the API.

locals {
  ai_suffix          = substr(md5("${data.azurerm_client_config.current.subscription_id}-${var.env}"), 0, 6)
  search_location    = coalesce(var.search_location, var.location)
  doc_intel_location = coalesce(var.document_intelligence_location, var.location)
}

resource "azurerm_search_service" "main" {
  name                = "srch-edi-${var.env}-${local.ai_suffix}"
  resource_group_name = azurerm_resource_group.main.name
  location            = local.search_location
  sku                 = var.search_sku
  replica_count       = var.search_sku == "free" ? null : 1
  partition_count     = var.search_sku == "free" ? null : 1
  # Semantic ranker is not available on the free tier.
  semantic_search_sku = var.search_sku == "free" ? null : var.search_semantic_sku

  # Keys for the ingestion operator, Entra ID (RBAC) for the app's managed identity.
  local_authentication_enabled  = true
  authentication_failure_mode   = "http401WithBearerChallenge"
  public_network_access_enabled = true
  tags                          = local.tags
}

resource "azurerm_role_assignment" "apps_search_reader" {
  scope                = azurerm_search_service.main.id
  role_definition_name = "Search Index Data Reader"
  principal_id         = azurerm_user_assigned_identity.apps.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_cognitive_account" "document_intelligence" {
  name                  = "di-edi-${var.env}-${local.ai_suffix}"
  resource_group_name   = azurerm_resource_group.main.name
  location              = local.doc_intel_location
  kind                  = "FormRecognizer"
  sku_name              = var.document_intelligence_sku
  custom_subdomain_name = "di-edi-${var.env}-${local.ai_suffix}"
  # Keys are used by the ingestion operator; Entra ID works through the custom subdomain.
  local_auth_enabled            = true
  public_network_access_enabled = true
  tags                          = local.tags
}
