"""TRACER's connector for Odoo 18: exports what TRACER must know, carries out what it decides.

Runs beside TRACER, from the same image, with its own settings; TRACER itself knows nothing about
Odoo. Tried with Odoo 18 Community (Sales, Purchase, Inventory; deliveries in one step).

    ODOO_URL, ODOO_DATABASE, ODOO_LOGIN   where, and as whom
    ODOO_API_KEY                          of that user (Odoo: Preferences, Account Security)
    CONNECTOR_TOKEN                       what TRACER sends (the ``token`` in CONNECTORS)
    ASSUMED_SUPPLY                        how many pieces a supplier can deliver, if you buy
    TRANSFER_COST, TRANSFER_DAYS          per piece between warehouses, if you have several
    TRACER_URL, TRACER_TOKEN              where to send the export (an admin's token)
    EXPORT_EVERY_SECONDS                  default 900

Run: uvicorn --factory tracer.entrypoints.odoo.app:create_connector --port 8200
"""

import asyncio
import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Final

import httpx2
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings

from tracer.entrypoints.odoo.client import Odoo, OdooError
from tracer.entrypoints.odoo.export import Known, export
from tracer.entrypoints.odoo.operations import NotPossibleError, Operations

ROWS_PER_FILE: Final = 10_000

logger = logging.getLogger(__name__)


class ConnectorSettings(BaseSettings):
    odoo_url: str
    odoo_database: str
    odoo_login: str
    odoo_api_key: SecretStr
    connector_token: SecretStr = Field(min_length=16)
    assumed_supply: int | None = Field(default=None, gt=0)
    transfer_cost: Decimal | None = Field(default=None, ge=0)
    transfer_days: int = Field(default=1, ge=0)
    tracer_url: str = ""
    tracer_token: SecretStr = SecretStr("")
    export_every_seconds: int = Field(default=900, ge=60)


class OperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(min_length=1, max_length=100)
    payload: dict[str, str]


def create_connector(settings: ConnectorSettings | None = None) -> FastAPI:
    settings = settings or ConnectorSettings()
    expected = f"Bearer {settings.connector_token.get_secret_value()}".encode()
    client = httpx2.AsyncClient(base_url=settings.odoo_url, timeout=60)
    odoo = Odoo(
        client,
        database=settings.odoo_database,
        login=settings.odoo_login,
        password=settings.odoo_api_key.get_secret_value(),
    )
    operations = Operations(odoo)

    known = Known(settings.assumed_supply, settings.transfer_cost, settings.transfer_days)

    async def current() -> dict[str, Any]:
        return await export(odoo, datetime.now(UTC), known=known)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logging.basicConfig(level=logging.INFO)
        sender = asyncio.create_task(_keep_sending(settings, current))
        yield
        sender.cancel()
        await client.aclose()

    app = FastAPI(title="TRACER connector for Odoo", lifespan=lifespan)

    @app.exception_handler(NotPossibleError)
    @app.exception_handler(OdooError)
    async def refused(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, 422)

    @app.exception_handler(httpx2.ConnectError)
    @app.exception_handler(httpx2.ConnectTimeout)
    async def unreachable(_: Request, __: Exception) -> JSONResponse:
        return JSONResponse({"detail": "Odoo cannot be reached"}, 503)

    def authorise(authorization: Annotated[str, Header()] = "") -> None:
        if not hmac.compare_digest(authorization.encode(), expected):
            raise HTTPException(401, "unknown token")

    secured = [Depends(authorise)]

    @app.post("/operations", dependencies=secured)
    async def submit(
        body: OperationRequest, idempotency_key: Annotated[str, Header(min_length=8)]
    ) -> dict[str, str]:
        return {"reference": await operations.submit(idempotency_key, body.operation, body.payload)}

    @app.get("/operations/{key}", dependencies=secured)
    async def find(key: str) -> dict[str, str]:
        if (reference := await operations.find(key)) is None:
            raise HTTPException(404, "unknown key")
        return {"reference": reference}

    @app.post("/operations/{key}/reversal", dependencies=secured, status_code=204)
    async def reverse(key: str) -> Response:
        if not await operations.reverse(key):
            raise HTTPException(404, "unknown key")
        return Response(status_code=204)

    @app.get("/export", dependencies=secured)
    async def show_export() -> dict[str, Any]:
        return await current()

    return app


async def _keep_sending(settings: ConnectorSettings, current: Any) -> None:
    if not settings.tracer_url:
        return
    headers = {"Authorization": f"Bearer {settings.tracer_token.get_secret_value()}"}
    async with httpx2.AsyncClient(
        base_url=settings.tracer_url, headers=headers, timeout=600
    ) as tracer:
        while True:
            try:
                await _send(tracer, await current())
            except (httpx2.HTTPError, OdooError) as error:  # the next round tries again
                logger.warning("export failed: %s", error)
            await asyncio.sleep(settings.export_every_seconds)


async def _send(tracer: httpx2.AsyncClient, file: dict[str, Any]) -> None:
    """In parts, things before the links between them."""
    for kind in ("entities", "relations"):
        for start in range(0, len(file[kind]), ROWS_PER_FILE):
            part = {"source_system": file["source_system"], "entities": [], "relations": []}
            part[kind] = file[kind][start : start + ROWS_PER_FILE]
            response = await tracer.post("/api/v1/master-data", json=part)
            response.raise_for_status()
            logger.info("%s sent: %s", kind, response.json())
