variable "env" {
  description = "Environment name, used in resource names and tags."
  type        = string
}

variable "location" {
  description = "Azure region. Must be allowed by the subscription's policies."
  type        = string
}
