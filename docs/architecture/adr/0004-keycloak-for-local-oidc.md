# 0004. Keycloak for local OIDC, Entra ID for Azure

- Status: Accepted
- Date: 2026-12-09

## Context
OAuth2/OIDC is required and the app must run fully locally with Docker, then move to Azure.

## Decision
Local: Keycloak realm `edi` imported from `infra/keycloak/realm-edi.json` (public SPA client with PKCE, audience mapper `edi-api`, realm roles = application roles, demo users whose password comes from `EDI_DEMO_USER_PASSWORD`). Azure: Microsoft Entra ID app roles mapped to the same role names. The backend is IdP-agnostic: issuer, audience, JWKS URL and roles claim path are configuration.

## Consequences
No code change between environments; only `EDI_AUTH__*` (e.g. `EDI_AUTH__ROLES_CLAIM=roles` for Entra ID).
