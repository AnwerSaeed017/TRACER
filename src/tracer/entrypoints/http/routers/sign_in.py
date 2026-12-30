"""How people get a token: from their company's identity provider, or, in a demo, by asking."""

from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from tracer.entrypoints.http.dependencies import ContainerDep
from tracer.modules.governance.application.single_sign_on import SignInRequest
from tracer.modules.governance.domain.access import Role
from tracer.shared.errors import NotFoundError
from tracer.shared.identifiers import TenantId

router = APIRouter(prefix="/api/v1/sign-in", tags=["sign-in"])

DEMO_SESSION = timedelta(hours=8)
Opaque = Annotated[str, Field(min_length=1, max_length=4096)]


class ProviderOut(BaseModel):
    name: str
    label: str


class WaysOut(BaseModel):
    providers: list[ProviderOut]
    demo: bool


class AuthorizationOut(BaseModel):
    endpoint: str
    client_id: str
    scope: str


class ReturnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Opaque
    code_verifier: Opaque
    nonce: Opaque
    redirect_uri: Opaque


class DemoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["planner", "approver", "admin"]


class TokenOut(BaseModel):
    token: str


@router.get("", summary="The ways to sign in here")
async def ways(container: ContainerDep) -> WaysOut:
    labels = container.single_sign_on.labels()
    return WaysOut(
        providers=[ProviderOut(name=name, label=label) for name, label in labels.items()],
        demo=container.settings.demo_tenant is not None,
    )


@router.post("/demo", summary="Look around in the demo company (only if this is a demo)")
async def demo(body: DemoIn, container: ContainerDep) -> TokenOut:
    tenant = container.settings.demo_tenant
    if tenant is None:
        raise NotFoundError("this is not a demo")
    role = Role(body.role)
    token = await container.access.issue_token(
        TenantId(tenant), name=f"Demo {role}", role=role, lifetime=DEMO_SESSION
    )
    return TokenOut(token=token)


@router.get("/{provider}", summary="Where to send the browser")
async def authorization(provider: str, container: ContainerDep) -> AuthorizationOut:
    found = await container.single_sign_on.authorization(provider)
    return AuthorizationOut(endpoint=found.endpoint, client_id=found.client_id, scope=found.scope)


@router.post("/{provider}", summary="Finish: exchange the provider's code for a token")
async def finish(provider: str, body: ReturnIn, container: ContainerDep) -> TokenOut:
    request = SignInRequest(**body.model_dump())
    return TokenOut(token=await container.single_sign_on.sign_in(provider, request))
