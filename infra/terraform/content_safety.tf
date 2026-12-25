# Guardrails: Azure AI Content Safety for Prompt Shields (user prompt attacks and injected
# instructions in retrieved documents). Groundedness detection is not available on F0; the
# backend checks groundedness with its own guard model instead.
#
# The backend calls the service with its managed identity (Cognitive Services User through the
# custom subdomain); the key is output for local development only.

locals {
  content_safety_location = coalesce(var.content_safety_location, var.location)
  content_safety_name     = "cs-edi-${var.env}-${local.ai_suffix}"
}

resource "azurerm_cognitive_account" "content_safety" {
  name                  = local.content_safety_name
  resource_group_name   = azurerm_resource_group.main.name
  location              = local.content_safety_location
  kind                  = "ContentSafety"
  sku_name              = var.content_safety_sku
  custom_subdomain_name = local.content_safety_name
  # Keys only for local development; staging/production use the managed identity.
  local_auth_enabled            = var.content_safety_local_auth
  public_network_access_enabled = true
  tags                          = local.tags
}

resource "azurerm_role_assignment" "apps_content_safety_user" {
  scope                = azurerm_cognitive_account.content_safety.id
  role_definition_name = "Cognitive Services User"
  principal_id         = azurerm_user_assigned_identity.apps.principal_id
  principal_type       = "ServicePrincipal"
}
