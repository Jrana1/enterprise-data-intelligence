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
