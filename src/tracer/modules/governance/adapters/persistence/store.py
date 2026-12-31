from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracer.modules.governance.adapters.persistence.models import (
    ApiTokenRecord,
    TenantPolicyRecord,
    TenantRecord,
)
from tracer.modules.governance.application.ports import PolicyVersion, StoredToken, Tenant
from tracer.modules.governance.domain.access import Principal, Role
from tracer.modules.governance.domain.policy import Policy
from tracer.shared.identifiers import TenantId, UserId


class SqlAlchemyGovernanceStore:
    """Single-statement operations, each in its own transaction."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def add_tenant(self, tenant: Tenant, at: datetime) -> None:
        async with self._sessions.begin() as session:
            await session.execute(
                insert(TenantRecord)
                .values(id=tenant.id.value, name=tenant.name, created_at=at)
                .on_conflict_do_nothing()
            )

    async def tenant(self, tenant_id: TenantId) -> Tenant | None:
        async with self._sessions() as session:
            row = await session.get(TenantRecord, tenant_id.value)
        return None if row is None else Tenant(TenantId(row.id), row.name)

    async def add_token(self, token: StoredToken, digest: str, at: datetime) -> None:
        async with self._sessions.begin() as session:
            session.add(
                ApiTokenRecord(
                    id=token.id,
                    tenant_id=token.principal.tenant_id.value,
                    user_id=token.principal.user_id.value,
                    name=token.principal.name,
                    role=token.principal.role.value,
                    token_sha256=digest,
                    created_at=at,
                    expires_at=token.expires_at,
                )
            )

    async def token(self, digest: str) -> StoredToken | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(ApiTokenRecord).where(ApiTokenRecord.token_sha256 == digest)
            )
        return None if row is None else _stored(row)

    async def tokens(self, tenant_id: TenantId, role: Role) -> list[StoredToken]:
        row = ApiTokenRecord
        async with self._sessions() as session:
            rows = await session.scalars(
                select(row)
                .where(
                    row.tenant_id == tenant_id.value,
                    row.role == role.value,
                    row.revoked_at.is_(None),
                )
                .order_by(row.created_at)
            )
            return [_stored(r) for r in rows]

    async def names(self, tenant_id: TenantId) -> dict[UserId, str]:
        async with self._sessions() as session:
            rows = await session.execute(
                select(ApiTokenRecord.user_id, ApiTokenRecord.name)
                .where(ApiTokenRecord.tenant_id == tenant_id.value)
                .order_by(ApiTokenRecord.created_at)
            )
            return {UserId(user): name for user, name in rows}

    async def revoke_token(self, tenant_id: TenantId, token_id: UUID, at: datetime) -> bool:
        async with self._sessions.begin() as session:
            revoked = await session.scalar(
                update(ApiTokenRecord)
                .where(
                    ApiTokenRecord.id == token_id,
                    ApiTokenRecord.tenant_id == tenant_id.value,
                    ApiTokenRecord.revoked_at.is_(None),
                )
                .values(revoked_at=at)
                .returning(ApiTokenRecord.id)
            )
        return revoked is not None

    async def latest_policy(self, tenant_id: TenantId) -> PolicyVersion | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(TenantPolicyRecord)
                .where(TenantPolicyRecord.tenant_id == tenant_id.value)
                .order_by(TenantPolicyRecord.version.desc())
                .limit(1)
            )
        if row is None:
            return None
        return PolicyVersion(
            row.version, Policy.from_json(row.content), row.created_at, row.created_by
        )

    async def add_policy(self, tenant_id: TenantId, version: PolicyVersion) -> bool:
        async with self._sessions.begin() as session:
            added = await session.scalar(
                insert(TenantPolicyRecord)
                .values(
                    tenant_id=tenant_id.value,
                    version=version.version,
                    content=version.policy.to_json(),
                    created_at=version.created_at,
                    created_by=version.created_by,
                )
                .on_conflict_do_nothing()
                .returning(TenantPolicyRecord.version)
            )
        return added is not None


def _stored(row: ApiTokenRecord) -> StoredToken:
    principal = Principal(TenantId(row.tenant_id), UserId(row.user_id), row.name, Role(row.role))
    return StoredToken(row.id, principal, row.expires_at, row.revoked_at is not None)
