"""OpenID Connect: authorization code flow with PKCE, completed on the server.

The browser only carries a one-time code. The client secret, the exchange and the ID token stay
here. The token must be signed with a key the provider publishes now, name this issuer and this
client, still be valid, and carry the nonce of the sign-in the browser started.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final

import httpx2
import jwt

from tracer.modules.governance.application.single_sign_on import (
    Authorization,
    Identity,
    IdentityProviderError,
    SignInRequest,
)
from tracer.shared.clock import Clock
from tracer.shared.errors import AuthenticationError

# Only signatures made with a private key: "none" and shared secrets are never accepted.
_ALGORITHMS: Final = ("RS256", "PS256", "ES256", "EdDSA")
_CLOCK_SKEW: Final = timedelta(seconds=60)
_MAX_NAME: Final = 100


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenIdClient:
    issuer: str
    client_id: str
    client_secret: str
    scope: str
    groups_claim: str

    def __repr__(self) -> str:  # never print the secret
        return f"OpenIdClient({self.issuer!r}, {self.client_id!r})"


class OpenIdConnectProvider:
    def __init__(self, http: httpx2.AsyncClient, client: OpenIdClient, clock: Clock) -> None:
        self._http = http
        self._client = client
        self._clock = clock
        self._configuration: Mapping[str, Any] | None = None

    async def authorization(self) -> Authorization:
        found = await self._discover()
        return Authorization(
            str(found["authorization_endpoint"]), self._client.client_id, self._client.scope
        )

    async def identify(self, request: SignInRequest) -> Identity:
        found = await self._discover()
        answer, keys = await asyncio.gather(
            self._http.post(
                str(found["token_endpoint"]),
                data={
                    "grant_type": "authorization_code",
                    "code": request.code,
                    "code_verifier": request.code_verifier,
                    "redirect_uri": request.redirect_uri,
                    "client_id": self._client.client_id,
                    "client_secret": self._client.client_secret,
                },
            ),
            self._get(str(found["jwks_uri"])),
            return_exceptions=True,
        )
        if isinstance(keys, BaseException):
            raise keys
        if isinstance(answer, httpx2.HTTPError):
            raise IdentityProviderError("the identity provider cannot be reached") from None
        if isinstance(answer, BaseException):
            raise answer
        if answer.status_code in (400, 401):  # a used, foreign or expired code
            raise AuthenticationError
        try:
            token = answer.raise_for_status().json()["id_token"]
        except (httpx2.HTTPError, ValueError, KeyError, TypeError):
            raise IdentityProviderError("the identity provider gave no identity") from None
        return self._identity(self._verified(str(token), keys, request.nonce))

    def _verified(self, token: str, keys: Mapping[str, Any], nonce: str) -> Mapping[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
            [key] = [
                k
                for k in jwt.PyJWKSet.from_dict(dict(keys)).keys
                if k.key_id == header.get("kid") and k.public_key_use in (None, "sig")
            ]
            claims: Mapping[str, Any] = jwt.decode(
                token,
                key,
                algorithms=_ALGORITHMS,
                audience=self._client.client_id,
                issuer=self._client.issuer,
                # Times are compared below, with the clock everything else uses.
                options={
                    "require": ["iss", "aud", "sub", "exp", "iat"],
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
        except (jwt.PyJWTError, ValueError):
            raise AuthenticationError from None
        now = self._clock.now().timestamp()
        skew = _CLOCK_SKEW.total_seconds()
        current = claims["exp"] > now - skew and claims["iat"] < now + skew
        if not current or claims.get("nonce") != nonce:
            raise AuthenticationError
        return claims

    def _identity(self, claims: Mapping[str, Any]) -> Identity:
        groups = claims.get(self._client.groups_claim, [])
        name = claims.get("name") or claims.get("preferred_username") or claims.get("email")
        return Identity(
            issuer=self._client.issuer,
            subject=str(claims["sub"]),
            name=str(name or claims["sub"])[:_MAX_NAME],
            groups=frozenset([groups] if isinstance(groups, str) else map(str, groups)),
        )

    async def _discover(self) -> Mapping[str, Any]:
        if self._configuration is None:
            url = f"{self._client.issuer.rstrip('/')}/.well-known/openid-configuration"
            found = await self._get(url)
            if found.get("issuer") != self._client.issuer:
                raise IdentityProviderError("the identity provider answers under another name")
            self._configuration = found
        return self._configuration

    async def _get(self, url: str) -> Mapping[str, Any]:
        try:
            body = (await self._http.get(url)).raise_for_status().json()
        except (httpx2.HTTPError, ValueError):
            raise IdentityProviderError("the identity provider cannot be reached") from None
        if not isinstance(body, dict):
            raise IdentityProviderError("the identity provider's answer makes no sense")
        return body
