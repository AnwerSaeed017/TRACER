"""Use cases: tenants, API tokens and tenant policy.

Tokens are random 256-bit strings shown once; only their SHA-256 is stored. (A slow password hash
is unnecessary: there is nothing to guess in 256 random bits.) Single sign-on issues the same
tokens (``single_sign_on.py``).
"""

import hashlib
import secrets
from collections.abc import Mapping
from datetime import timedelta
from typing import Any, Final
from uuid import UUID, uuid4

from tracer.modules.governance.application.ports import (
    GovernanceStore,
    PolicyVersion,
    StoredToken,
    Tenant,
)
from tracer.modules.governance.domain.access import Principal, Role
from tracer.modules.governance.domain.policy import Policy
from tracer.shared.clock import Clock
from tracer.shared.errors import AuthenticationError, ConcurrencyConflictError, NotFoundError
from tracer.shared.guards import require_text
from tracer.shared.identifiers import TenantId, UserId

TOKEN_PREFIX: Final = "trc_"  # noqa: S105  # makes a leaked token recognisable to scanners
DEFAULT_LIFETIME: Final = timedelta(days=90)
CONNECTION_LIFETIME: Final = timedelta(days=365)  # nobody is there to sign in again every quarter


class AccessControl:
    def __init__(self, store: GovernanceStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    async def create_tenant(self, name: str, tenant_id: TenantId | None = None) -> Tenant:
        tenant = Tenant(
            tenant_id or TenantId.new(), require_text(name, "tenant name", max_length=200)
        )
        await self._store.add_tenant(tenant, self._clock.now())
        return tenant

    async def tenant(self, tenant_id: TenantId) -> Tenant:
        tenant = await self._store.tenant(tenant_id)
        if tenant is None:
            raise NotFoundError(f"tenant {tenant_id} does not exist")
        return tenant

    async def issue_token(
        self,
        tenant_id: TenantId,
        *,
        name: str,
        role: Role,
        user_id: UserId | None = None,
        lifetime: timedelta = DEFAULT_LIFETIME,
    ) -> str:
        """The token itself. It cannot be shown again."""
        await self.tenant(tenant_id)
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        principal = Principal(
            tenant_id, user_id or UserId.new(), require_text(name, "name", max_length=100), role
        )
        now = self._clock.now()
        stored = StoredToken(uuid4(), principal, now + lifetime, revoked=False)
        await self._store.add_token(stored, _digest(token), now)
        return token

    async def authenticate(self, token: str) -> Principal:
        """One answer for every failure: the caller learns nothing about why."""
        stored = await self._store.token(_digest(token))
        if stored is None or stored.revoked or stored.expires_at <= self._clock.now():
            raise AuthenticationError
        return stored.principal

    async def names(self, tenant_id: TenantId) -> dict[UserId, str]:
        return await self._store.names(tenant_id)

    async def revoke_token(self, tenant_id: TenantId, token_id: UUID) -> None:
        if not await self._store.revoke_token(tenant_id, token_id, self._clock.now()):
            raise NotFoundError(f"token {token_id} does not exist or is already revoked")

    # ------------------------------------------------------------ connections

    async def connections(self, by: Principal) -> list[StoredToken]:
        """The programs that may bring data in."""
        by.require(Role.ADMIN)
        return await self._store.tokens(by.tenant_id, Role.CONNECTOR)

    async def connect(self, by: Principal, name: str) -> str:
        by.require(Role.ADMIN)
        return await self.issue_token(
            by.tenant_id, name=name, role=Role.CONNECTOR, lifetime=CONNECTION_LIFETIME
        )

    async def disconnect(self, by: Principal, token_id: UUID) -> None:
        if token_id not in {t.id for t in await self.connections(by)}:
            raise NotFoundError(f"connection {token_id} does not exist or is already ended")
        await self.revoke_token(by.tenant_id, token_id)

    # ----------------------------------------------------------------- policy

    async def policy(self, tenant_id: TenantId) -> PolicyVersion:
        stored = await self._store.latest_policy(tenant_id)
        return stored or PolicyVersion(0, Policy(), None, None)

    async def change_policy(self, by: Principal, changes: Mapping[str, Any]) -> PolicyVersion:
        """Publish a new version: the current policy with these settings replaced."""
        by.require(Role.ADMIN)
        current = await self.policy(by.tenant_id)
        policy = current.policy.changed(changes)
        new = PolicyVersion(current.version + 1, policy, self._clock.now(), by.name)
        if not await self._store.add_policy(by.tenant_id, new):
            raise ConcurrencyConflictError("policy", str(by.tenant_id), current.version)
        return new


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
