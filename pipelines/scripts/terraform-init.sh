#!/usr/bin/env bash
# Source from an AzureCLI@2 inline script that has `addSpnToEnvironment: true`.
# Exports the ARM_* variables Terraform needs for workload identity federation (OIDC)
# and initialises infra/terraform against the remote state.
# Requires: TF_STATE_RG, TF_STATE_SA (pipeline variables) and the repository root as cwd.
set -euo pipefail

export ARM_CLIENT_ID="$servicePrincipalId"
export ARM_TENANT_ID="$tenantId"
export ARM_OIDC_TOKEN="$idToken"
export ARM_USE_OIDC=true
ARM_SUBSCRIPTION_ID="$(az account show --query id -o tsv)"
export ARM_SUBSCRIPTION_ID

terraform -chdir=infra/terraform init -input=false \
  -backend-config="resource_group_name=${TF_STATE_RG}" \
  -backend-config="storage_account_name=${TF_STATE_SA}" \
  -backend-config="container_name=tfstate" \
  -backend-config="key=dev.tfstate" \
  -backend-config="use_azuread_auth=true"
