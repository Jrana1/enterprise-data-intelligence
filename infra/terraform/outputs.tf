output "resource_group_name" {
  value = azurerm_resource_group.main.name
}

output "log_analytics_workspace_id" {
  value = azurerm_log_analytics_workspace.main.id
}

output "acr_name" {
  value = azurerm_container_registry.main.name
}

output "acr_login_server" {
  value = azurerm_container_registry.main.login_server
}

output "backend_url" {
  value = local.backend_url
}

output "frontend_url" {
  value = local.frontend_url
}

output "sql_server_fqdn" {
  value = azurerm_mssql_server.main.fully_qualified_domain_name
}

output "sql_database_name" {
  value = azurerm_mssql_database.main.name
}

output "sql_admin_password" {
  value     = random_password.sql_admin.result
  sensitive = true
}

output "search_endpoint" {
  value = "https://${azurerm_search_service.main.name}.search.windows.net"
}

# For the ingestion operator only (the app uses its managed identity with read-only access).
output "search_admin_key" {
  value     = azurerm_search_service.main.primary_key
  sensitive = true
}

output "document_intelligence_endpoint" {
  value = azurerm_cognitive_account.document_intelligence.endpoint
}

output "document_intelligence_key" {
  value     = azurerm_cognitive_account.document_intelligence.primary_access_key
  sensitive = true
}

output "content_safety_endpoint" {
  value = azurerm_cognitive_account.content_safety.endpoint
}

# For local development only (the app uses its managed identity).
output "content_safety_key" {
  value     = azurerm_cognitive_account.content_safety.primary_access_key
  sensitive = true
}
