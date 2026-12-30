"""Signing in through a company's provider, and every way a provider's answer can be wrong."""

import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qsl

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import T0, make_settings
from tracer.bootstrap.composition_root import build_container
from tracer.entrypoints.http.app import create_app
from tracer.modules.governance.application.single_sign_on import SESSION
from tracer.shared.clock import FrozenClock
from tracer.shared.identifiers import TenantId

pytestmark = pytest.mark.integration

ISSUER = "https://login.acme.example"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
RETURN = {
    "code": "one-time",
    "code_verifier": "kept-by-the-browser",
    "nonce": "n-1",
    "redirect_uri": "http://tracer/",
}


class Provider:
    """The company's identity provider. ``claims`` and ``key`` can be bent by a test."""

    def __init__(self) -> None:
        now = int(T0.timestamp())
        self.claims: dict[str, Any] = {
            "iss": ISSUER, "aud": "tracer", "sub": "u-17", "exp": now + 300, "iat": now,
            "nonce": "n-1", "name": "Amira Khan", "groups": ["staff", "logistics-leads"],
        }  # fmt: skip
        self.key: Any = KEY
        self.algorithm = "RS256"
        self.code = "one-time"
        self.app = FastAPI()

        @self.app.get("/.well-known/openid-configuration")
        async def configuration() -> dict[str, str]:
            return {
                "issuer": ISSUER,
                "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token",
                "jwks_uri": f"{ISSUER}/keys",
            }

        @self.app.get("/keys")
        async def keys() -> dict[str, Any]:
            public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
            return {"keys": [public | {"kid": "k1", "use": "sig", "alg": "RS256"}]}

        @self.app.post("/token")
        async def token(request: Request) -> dict[str, str]:
            sent = dict(parse_qsl((await request.body()).decode()))
            wanted = {"code": self.code, "code_verifier": "kept-by-the-browser",
                      "client_id": "tracer", "client_secret": "s3cret"}  # fmt: skip
            if not wanted.items() <= sent.items():
                raise HTTPException(400, "invalid_grant")
            self.code = "used"
            signed = jwt.encode(
                self.claims, self.key, algorithm=self.algorithm, headers={"kid": "k1"}
            )
            return {"id_token": signed}


@pytest.fixture
def provider() -> Provider:
    return Provider()


@pytest.fixture
async def client(
    sessions: async_sessionmaker[AsyncSession], test_database_url: str, provider: Provider
) -> AsyncIterator[httpx2.AsyncClient]:
    tenant = TenantId.new()
    settings = make_settings(
        database_url=test_database_url,
        identity_providers=[
            {
                "name": "acme", "label": "Acme", "tenant_id": str(tenant), "issuer": ISSUER,
                "client_id": "tracer", "client_secret": "s3cret",
                "roles": {"staff": "viewer", "logistics-leads": "approver"},
            }
        ],
    )  # fmt: skip
    container = build_container(
        settings,
        FrozenClock(T0),
        identity_client=httpx2.AsyncClient(transport=httpx2.ASGITransport(app=provider.app)),
    )
    await container.access.create_tenant("Acme", tenant)
    transport = httpx2.ASGITransport(app=create_app(container))
    async with httpx2.AsyncClient(transport=transport, base_url="http://tracer") as client:
        yield client
    await container.aclose()


async def test_the_company_says_who_it_is_and_its_groups_say_what_they_may(
    client: httpx2.AsyncClient, provider: Provider
) -> None:
    assert (await client.get("/api/v1/sign-in")).json() == {
        "providers": [{"name": "acme", "label": "Acme"}],
        "demo": False,
    }
    where = (await client.get("/api/v1/sign-in/acme")).json()
    assert where["endpoint"] == f"{ISSUER}/authorize"
    assert where["client_id"] == "tracer"

    async def user() -> dict[str, Any]:
        token = (await client.post("/api/v1/sign-in/acme", json=RETURN)).json()["token"]
        me = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200, me.text
        return dict(me.json())

    first = await user()
    assert (first["name"], first["role"], first["tenant"]) == ("Amira Khan", "approver", "Acme")
    again = await client.post("/api/v1/sign-in/acme", json=RETURN)
    assert again.status_code == 401  # a code works once
    provider.code = "one-time"
    assert (await user())["user_id"] == first["user_id"]  # one person, one vote


async def test_a_session_ends_after_a_working_day(client: httpx2.AsyncClient) -> None:
    token = (await client.post("/api/v1/sign-in/acme", json=RETURN)).json()["token"]
    clock = client._transport.app.state.container.clock  # type: ignore[attr-defined]
    clock.advance(SESSION)
    me = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 401


@pytest.mark.parametrize(
    "bent",
    [
        {"aud": "another-application"},
        {"iss": "https://evil.example"},
        {"nonce": "from another browser"},
        {"exp": int(T0.timestamp()) - 3600},
        {"iat": int(T0.timestamp()) + 3600},
    ],
)
async def test_an_identity_meant_for_something_else_is_refused(
    client: httpx2.AsyncClient, provider: Provider, bent: dict[str, Any]
) -> None:
    provider.claims |= bent
    assert (await client.post("/api/v1/sign-in/acme", json=RETURN)).status_code == 401


@pytest.mark.parametrize(
    ("key", "algorithm"), [(OTHER_KEY, "RS256"), (None, "none"), ("x" * 64, "HS256")]
)
async def test_only_the_providers_own_signature_counts(
    client: httpx2.AsyncClient, provider: Provider, key: Any, algorithm: str
) -> None:
    provider.key, provider.algorithm = key, algorithm
    assert (await client.post("/api/v1/sign-in/acme", json=RETURN)).status_code == 401


async def test_without_a_known_group_there_is_no_access(
    client: httpx2.AsyncClient, provider: Provider
) -> None:
    provider.claims["groups"] = ["canteen"]
    answer = await client.post("/api/v1/sign-in/acme", json=RETURN)
    assert answer.status_code == 403
    assert "none of your groups" in answer.json()["detail"]


async def test_the_demo_door_is_closed_unless_somebody_opened_it(
    client: httpx2.AsyncClient,
) -> None:
    assert (await client.post("/api/v1/sign-in/demo", json={"role": "admin"})).status_code == 404
    assert (await client.get("/api/v1/sign-in/other")).status_code == 404
