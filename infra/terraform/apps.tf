locals {
  backend_app_name  = "ca-${local.name}-backend"
  frontend_app_name = "ca-${local.name}-frontend"

  # External ingress FQDNs are "<app>.<environment default domain>", so both URLs are known as soon
  # as the environment exists. This lets CI build the frontend image before the apps are deployed.
  backend_url  = "https://${local.backend_app_name}.${azurerm_container_app_environment.main.default_domain}"
  frontend_url = "https://${local.frontend_app_name}.${azurerm_container_app_environment.main.default_domain}"

  has_mistral  = nonsensitive(var.mistral_api_key != "")
  has_typesafe = nonsensitive(var.typesafe_api_key != "")
  mistral_env = {
    EDI_RAG_MODEL__PROVIDER         = "mistral"
    EDI_RAG_MODEL__MODEL            = var.mistral_chat_model
    EDI_ANSWER_MODEL__PROVIDER      = "mistral"
    EDI_ANSWER_MODEL__MODEL         = var.mistral_chat_model
    EDI_EMBEDDING_MODEL__PROVIDER   = "mistral"
    EDI_EMBEDDING_MODEL__MODEL      = "mistral-embed"
    EDI_EMBEDDING_MODEL__DIMENSIONS = "1024"
  }
  mistral_key_envs = [
    "EDI_RAG_MODEL__API_KEY",
    "EDI_ANSWER_MODEL__API_KEY",
    "EDI_EMBEDDING_MODEL__API_KEY",
  ]
}

resource "azurerm_container_app_environment" "main" {
  name                       = "cae-${local.name}"
  location                   = azurerm_resource_group.main.location
  resource_group_name        = azurerm_resource_group.main.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id
  tags                       = local.tags
}

resource "azurerm_container_app" "backend" {
  name                         = local.backend_app_name
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.apps.id]
  }

  registry {
    server   = azurerm_container_registry.main.login_server
    identity = azurerm_user_assigned_identity.apps.id
  }

  dynamic "secret" {
    for_each = local.has_sql_reader ? [1] : []
    content {
      name  = "mssql-dsn"
      value = local.mssql_dsn
    }
  }

  dynamic "secret" {
    for_each = local.has_mistral ? [1] : []
    content {
      name  = "mistral-api-key"
      value = var.mistral_api_key
    }
  }

  dynamic "secret" {
    for_each = local.has_typesafe ? [1] : []
    content {
      name  = "typesafe-api-key"
      value = var.typesafe_api_key
    }
  }

  ingress {
    external_enabled = true
    target_port      = 8000
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = 0
    max_replicas = 2

    http_scale_rule {
      name                = "http"
      concurrent_requests = "20"
    }

    container {
      name   = "backend"
      image  = var.backend_image
      cpu    = 0.5
      memory = "1Gi"

      env {
        name  = "EDI_CORS_ORIGINS"
        value = jsonencode([local.frontend_url])
      }
      env {
        name  = "EDI_LOG_LEVEL"
        value = "INFO"
      }
      # staging requires a configured identity provider and disables /docs and the dev sign-in.
      env {
        name  = "EDI_ENVIRONMENT"
        value = "staging"
      }
      env {
        name  = "EDI_AUTH__ISSUER_URL"
        value = "https://login.microsoftonline.com/${var.entra_tenant_id}/v2.0"
      }
      env {
        name  = "EDI_AUTH__JWKS_URL"
        value = "https://login.microsoftonline.com/${var.entra_tenant_id}/discovery/v2.0/keys"
      }
      env {
        name  = "EDI_AUTH__AUDIENCE"
        value = var.entra_api_client_id
      }
      env {
        name  = "EDI_AUTH__ROLES_CLAIM"
        value = "roles"
      }
      dynamic "env" {
        for_each = local.has_sql_reader ? [1] : []
        content {
          name        = "EDI_DATABASE__MSSQL_DSN"
          secret_name = "mssql-dsn"
        }
      }
      # Azure SQL Basic (5 DTU): few concurrent queries, generous timeout, and cached results for
      # the read-only sample data so repeat dashboard loads do not hit the database.
      env {
        name  = "EDI_DATABASE__MAX_CONCURRENT_QUERIES"
        value = "3"
      }
      env {
        name  = "EDI_DATABASE__QUERY_TIMEOUT_SECONDS"
        value = "60"
      }
      env {
        name  = "EDI_DATABASE__RESULT_CACHE_SECONDS"
        value = "900"
      }

      # --- Agentic RAG -------------------------------------------------------------------------
      # Managed identity (read-only index access) for Azure AI Search; no key in the app.
      env {
        name  = "AZURE_CLIENT_ID"
        value = azurerm_user_assigned_identity.apps.client_id
      }
      env {
        name  = "EDI_SEARCH__ENDPOINT"
        value = "https://${azurerm_search_service.main.name}.search.windows.net"
      }
      # Must match the semantic configuration created by ingestion; none on the free tier.
      dynamic "env" {
        for_each = var.search_sku == "free" ? [] : [1]
        content {
          name  = "EDI_SEARCH__SEMANTIC_CONFIGURATION"
          value = "edi-semantic"
        }
      }
      # No PostgreSQL in Azure yet: conversation state lives in memory per replica.
      env {
        name  = "EDI_ASSISTANT__CHECKPOINTER"
        value = "memory"
      }
      # Prompt Shields with the managed identity (Cognitive Services User).
      env {
        name  = "EDI_CONTENT_SAFETY__ENDPOINT"
        value = azurerm_cognitive_account.content_safety.endpoint
      }
      env {
        name  = "EDI_ROUTER_MODEL__MODEL"
        value = var.jev_model
      }
      dynamic "env" {
        for_each = local.has_typesafe ? [1] : []
        content {
          name        = "EDI_ROUTER_MODEL__API_KEY"
          secret_name = "typesafe-api-key"
        }
      }
      dynamic "env" {
        for_each = local.mistral_env
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = local.has_mistral ? local.mistral_key_envs : []
        content {
          name        = env.value
          secret_name = "mistral-api-key"
        }
      }

      liveness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/health/live"
      }
    }
  }

  depends_on = [azurerm_role_assignment.apps_acr_pull]
}

resource "azurerm_container_app" "frontend" {
  name                         = local.frontend_app_name
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.apps.id]
  }

  registry {
    server   = azurerm_container_registry.main.login_server
    identity = azurerm_user_assigned_identity.apps.id
  }

  ingress {
    external_enabled = true
    target_port      = 8080
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = 0
    max_replicas = 2

    container {
      name   = "frontend"
      image  = var.frontend_image
      cpu    = 0.25
      memory = "0.5Gi"
    }
  }

  depends_on = [azurerm_role_assignment.apps_acr_pull]
}
