locals {
  backend_app_name  = "ca-${local.name}-backend"
  frontend_app_name = "ca-${local.name}-frontend"

  # External ingress FQDNs are "<app>.<environment default domain>", so both URLs are known as soon
  # as the environment exists. This lets CI build the frontend image before the apps are deployed.
  backend_url  = "https://${local.backend_app_name}.${azurerm_container_app_environment.main.default_domain}"
  frontend_url = "https://${local.frontend_app_name}.${azurerm_container_app_environment.main.default_domain}"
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
