"""Who may do what. Roles are ordered: each one may do everything the ones before it may."""

from dataclasses import dataclass
from enum import StrEnum

from tracer.shared.errors import DomainError
from tracer.shared.identifiers import TenantId, UserId


class Role(StrEnum):
    VIEWER = "viewer"  # see everything of the tenant
    PLANNER = "planner"  # choose options, replan with limits, dismiss cases
    APPROVER = "approver"  # approve plans within the policy's limit
    ADMIN = "admin"  # change the policy

    def includes(self, other: "Role") -> bool:
        order = list(Role)
        return order.index(self) >= order.index(other)


class PermissionDeniedError(DomainError):
    """The caller is known, but may not do this."""


@dataclass(frozen=True, slots=True)
class Principal:
    tenant_id: TenantId
    user_id: UserId
    name: str
    role: Role

    def require(self, role: Role) -> None:
        if not self.role.includes(role):
            raise PermissionDeniedError(f"this needs the role {role}; you are {self.role}")
