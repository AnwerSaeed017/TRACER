"""FastAPI dependencies: how an endpoint receives what the composition root built."""

from typing import Annotated, cast

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from tracer.bootstrap.composition_root import Container
from tracer.modules.governance.domain.access import Principal
from tracer.platform.database.tenancy import work_for
from tracer.shared.errors import AuthenticationError

_bearer = HTTPBearer(auto_error=False, description="A token from `tracer token issue`")


def get_container(request: Request) -> Container:
    return cast(Container, request.app.state.container)


ContainerDep = Annotated[Container, Depends(get_container)]


async def get_principal(
    container: ContainerDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """Who is calling. The tenant always comes from here, never from a path or a body."""
    if credentials is None:
        raise AuthenticationError
    principal = await container.access.authenticate(credentials.credentials)
    work_for(principal.tenant_id.value)
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]
