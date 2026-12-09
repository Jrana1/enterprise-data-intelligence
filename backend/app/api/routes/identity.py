from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.config import ModelRole, Settings, get_settings
from app.security.dependencies import CurrentPrincipal, require_permissions
from app.security.permissions import Department, Permission, Principal

router = APIRouter(prefix="/api/v1", tags=["identity"])


class CurrentUser(BaseModel):
    subject: str
    username: str | None
    roles: list[str]
    permissions: list[Permission]
    departments: list[Department]


class ModelRoleStatus(BaseModel):
    role: ModelRole
    provider: str | None
    model: str | None
    configured: bool


@router.get("/me", response_model=CurrentUser)
async def me(principal: CurrentPrincipal) -> CurrentUser:
    return CurrentUser(
        subject=principal.subject,
        username=principal.username,
        roles=sorted(principal.roles),
        permissions=sorted(principal.permissions),
        departments=sorted(principal.departments),
    )


@router.get("/platform/models", response_model=list[ModelRoleStatus])
async def model_configuration(
    _: Annotated[Principal, Depends(require_permissions(Permission.MONITORING_READ))],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[ModelRoleStatus]:
    """Non-sensitive model configuration summary (never returns URLs or keys)."""
    result: list[ModelRoleStatus] = []
    for role in ModelRole:
        endpoint = settings.model_endpoint(role)
        result.append(
            ModelRoleStatus(
                role=role,
                provider=endpoint.provider,
                model=endpoint.model,
                configured=endpoint.is_configured,
            )
        )
    return result
