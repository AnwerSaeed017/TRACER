"""Sign in through the company's own identity provider (OpenID Connect).

The provider proves who somebody is; TRACER then issues its usual token, for one working day. So
the rest of the system knows only tokens, no request waits for the provider, and a person who
leaves the company is out after at most ``SESSION``.

What somebody may do comes from their groups: the tenant's settings map a group to a role, the
highest one counts, and without a mapped group there is no access. A person is the same user each
time (derived from issuer and subject), so nobody can approve a plan twice as two people.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Protocol
from uuid import NAMESPACE_URL, uuid5

from tracer.modules.governance.application.access_control import AccessControl
from tracer.modules.governance.domain.access import PermissionDeniedError, Role
from tracer.shared.errors import DomainError, NotFoundError
from tracer.shared.identifiers import TenantId, UserId

SESSION: Final = timedelta(hours=8)


class IdentityProviderError(DomainError):
    """The provider cannot be reached, or does not answer as a provider should."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderAccess:
    """One company's provider: whose people it signs in, and what its groups may do."""

    label: str
    tenant_id: TenantId
    roles: Mapping[str, Role]


@dataclass(frozen=True, slots=True, kw_only=True)
class SignInRequest:
    """What the browser brings back from the provider, and what it kept to prove it asked."""

    code: str
    code_verifier: str
    nonce: str
    redirect_uri: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Identity:
    issuer: str
    subject: str
    name: str
    groups: frozenset[str]


@dataclass(frozen=True, slots=True)
class Authorization:
    """Where the browser goes to sign in."""

    endpoint: str
    client_id: str
    scope: str


class IdentityProvider(Protocol):
    async def authorization(self) -> Authorization: ...

    async def identify(self, request: SignInRequest) -> Identity:
        """Raises AuthenticationError unless the provider vouches for exactly this sign-in."""
        ...


class SingleSignOn:
    def __init__(
        self,
        access: AccessControl,
        providers: Mapping[str, tuple[ProviderAccess, IdentityProvider]],
    ) -> None:
        self._access = access
        self._providers = providers

    def labels(self) -> dict[str, str]:
        return {name: access.label for name, (access, _) in self._providers.items()}

    async def authorization(self, name: str) -> Authorization:
        return await self._find(name)[1].authorization()

    async def sign_in(self, name: str, request: SignInRequest) -> str:
        """A TRACER token for the person the provider names."""
        access, provider = self._find(name)
        identity = await provider.identify(request)
        roles = [role for group, role in access.roles.items() if group in identity.groups]
        if not roles:
            raise PermissionDeniedError(
                f"{identity.name}, {access.label} knows you, but none of your groups has access "
                "to TRACER; ask your administrator"
            )
        return await self._access.issue_token(
            access.tenant_id,
            name=identity.name,
            role=max(roles, key=list(Role).index),
            user_id=UserId(uuid5(NAMESPACE_URL, f"{identity.issuer}#{identity.subject}")),
            lifetime=SESSION,
        )

    def _find(self, name: str) -> tuple[ProviderAccess, IdentityProvider]:
        if name not in self._providers:
            raise NotFoundError("this way to sign in is not set up")
        return self._providers[name]
