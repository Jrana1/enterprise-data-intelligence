variable "env" {
  description = "Environment name, used in resource names and tags."
  type        = string
}

variable "location" {
  description = "Azure region. Must be allowed by the subscription's policies."
  type        = string
}

variable "backend_image" {
  description = "Full backend image reference in ACR, e.g. <acr>.azurecr.io/edi-backend:<tag>. Set by the pipeline."
  type        = string
}

variable "frontend_image" {
  description = "Full frontend image reference in ACR, e.g. <acr>.azurecr.io/edi-frontend:<tag>. Set by the pipeline."
  type        = string
}

variable "entra_tenant_id" {
  description = "Microsoft Entra ID tenant (directory) ID that issues the access tokens."
  type        = string
}

variable "entra_api_client_id" {
  description = "Application (client) ID of the edi-api app registration; the access-token audience."
  type        = string
}

variable "sql_reader_password" {
  description = "Password of the read-only SQL user edi_reader. Empty = backend has no database."
  type        = string
  default     = ""
  sensitive   = true
}

variable "sql_admin_ip_addresses" {
  description = "Public IPs allowed to reach the SQL server directly (e.g. for the data import)."
  type        = list(string)
  default     = []
}

variable "sql_location" {
  description = "Region of the Azure SQL server; can differ from `location` where a subscription may not provision SQL (e.g. Azure for Students)."
  type        = string
}
