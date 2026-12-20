locals {
  # Includes the region: a server name stays reserved for a while after a failed provisioning.
  sql_server_name  = "sql-edi-${var.env}-${substr(md5("${data.azurerm_client_config.current.subscription_id}-${var.env}"), 0, 6)}-${var.sql_location}"
  sql_reader_login = "edi_reader"

  # Connection string for the backend's read-only login. Only built when the password is supplied
  # (secret pipeline variable SQL_READER_PASSWORD -> TF_VAR_sql_reader_password); without it the
  # dashboards answer 503 "Data source is unavailable".
  has_sql_reader = nonsensitive(var.sql_reader_password != "")
  mssql_dsn = join("", [
    "mssql+pyodbc://${local.sql_reader_login}:${urlencode(var.sql_reader_password)}",
    "@${azurerm_mssql_server.main.fully_qualified_domain_name}:1433/${azurerm_mssql_database.main.name}",
    "?driver=ODBC+Driver+18+for+SQL+Server&Encrypt=yes&TrustServerCertificate=no",
  ])
}

# The admin login is only used for the one-time data import and user management, never by the app.
resource "random_password" "sql_admin" {
  length           = 32
  special          = true
  override_special = "!#%*-_"
  min_upper        = 2
  min_lower        = 2
  min_numeric      = 2
  min_special      = 2
}

resource "azurerm_mssql_server" "main" {
  name                          = local.sql_server_name
  location                      = var.sql_location
  resource_group_name           = azurerm_resource_group.main.name
  version                       = "12.0"
  administrator_login           = "ediadmin"
  administrator_login_password  = random_password.sql_admin.result
  minimum_tls_version           = "1.2"
  public_network_access_enabled = true
  tags                          = local.tags
}

resource "azurerm_mssql_database" "main" {
  name                 = "AdventureWorks2022"
  server_id            = azurerm_mssql_server.main.id
  sku_name             = "Basic"
  max_size_gb          = 2
  collation            = "SQL_Latin1_General_CP1_CI_AS"
  storage_account_type = "Local"
  tags                 = local.tags
}

# Lets Azure services (the Container Apps) connect. Private networking is a later hardening step.
resource "azurerm_mssql_firewall_rule" "azure_services" {
  name             = "AllowAzureServices"
  server_id        = azurerm_mssql_server.main.id
  start_ip_address = "0.0.0.0"
  end_ip_address   = "0.0.0.0"
}

# Temporary admin access from a workstation (data import, maintenance). Pass the IP explicitly; a
# pipeline run without it removes the rule again.
resource "azurerm_mssql_firewall_rule" "admin_ips" {
  for_each         = toset(var.sql_admin_ip_addresses)
  name             = "admin-${replace(each.value, ".", "-")}"
  server_id        = azurerm_mssql_server.main.id
  start_ip_address = each.value
  end_ip_address   = each.value
}
