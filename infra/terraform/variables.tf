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

variable "search_location" {
  description = "Region of Azure AI Search. Null = `location`."
  type        = string
  default     = null
}

variable "search_sku" {
  description = "Azure AI Search tier: free (one per subscription, 50 MB, no semantic ranker), basic, standard."
  type        = string
  default     = "free"
  validation {
    condition     = contains(["free", "basic", "standard"], var.search_sku)
    error_message = "search_sku must be free, basic or standard."
  }
}

variable "search_semantic_sku" {
  description = "Semantic ranker plan on paid tiers: free (limited queries/month) or standard."
  type        = string
  default     = "free"
}

variable "document_intelligence_location" {
  description = "Region of Azure AI Document Intelligence. Null = `location`."
  type        = string
  default     = null
}

variable "document_intelligence_sku" {
  description = "F0 (free: 500 pages/month, only the first 2 pages of each document) or S0 (pay per page)."
  type        = string
  default     = "S0"
  validation {
    condition     = contains(["F0", "S0"], var.document_intelligence_sku)
    error_message = "document_intelligence_sku must be F0 or S0."
  }
}

variable "content_safety_location" {
  description = "Region of Azure AI Content Safety (must offer Prompt Shields). Null = `location`."
  type        = string
  default     = null
}

variable "content_safety_sku" {
  description = "F0 (free, 5 requests/s, no groundedness detection) or S0 (pay per 1,000 text records)."
  type        = string
  default     = "F0"
  validation {
    condition     = contains(["F0", "S0"], var.content_safety_sku)
    error_message = "content_safety_sku must be F0 or S0."
  }
}

variable "content_safety_local_auth" {
  description = "Allow key authentication on Content Safety (local development with backend/.env). Set false outside dev: the app uses its managed identity."
  type        = bool
  default     = true
}

variable "mistral_api_key" {
  description = "Mistral API key for the RAG specialists and embeddings. Empty = assistant unavailable."
  type        = string
  default     = ""
  sensitive   = true
}

variable "typesafe_api_key" {
  description = "TypeSafe API key for the Jev router. Empty = router fails closed (clarification)."
  type        = string
  default     = ""
  sensitive   = true
}

variable "mistral_chat_model" {
  description = "Mistral chat model ID for the department RAG agents and the answer composer."
  type        = string
  default     = "mistral-small-latest"
}

variable "jev_model" {
  description = "Jev model version; pin the concrete version reported by the API for reproducible routing."
  type        = string
  default     = "jev-latest"
}
