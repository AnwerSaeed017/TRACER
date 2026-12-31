from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from tracer.modules.governance.domain.access import Principal, Role
from tracer.modules.governance.domain.policy import Policy
from tracer.shared.identifiers import TenantId, UserId


@dataclass(frozen=True, slots=True)
class StoredToken:
    id: UUID
    principal: Principal
    expires_at: datetime
    revoked: bool


@dataclass(frozen=True, slots=True)
class PolicyVersion:
    version: int  # 0: the built-in defaults
    policy: Policy
    created_at: datetime | None
    created_by: str | None


@dataclass(frozen=True, slots=True)
class Tenant:
    id: TenantId
    name: str


class GovernanceStore(Protocol):
    async def add_tenant(self, tenant: Tenant, at: datetime) -> None: ...

    async def tenant(self, tenant_id: TenantId) -> Tenant | None: ...

    async def add_token(self, token: StoredToken, digest: str, at: datetime) -> None: ...

    async def token(self, digest: str) -> StoredToken | None: ...

    async def tokens(self, tenant_id: TenantId, role: Role) -> list[StoredToken]:
        """Those in use, oldest first."""
        ...

    async def names(self, tenant_id: TenantId) -> dict[UserId, str]:
        """Everyone who ever had access, so past decisions can be shown with a name."""
        ...

    async def revoke_token(self, tenant_id: TenantId, token_id: UUID, at: datetime) -> bool: ...

    async def latest_policy(self, tenant_id: TenantId) -> PolicyVersion | None: ...

    async def add_policy(self, tenant_id: TenantId, version: PolicyVersion) -> bool:
        """False if this version number was taken in the meantime."""
        ...


__all__ = ["GovernanceStore", "Policy", "PolicyVersion", "Role", "StoredToken", "Tenant"]
