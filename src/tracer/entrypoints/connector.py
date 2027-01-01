"""What every connector to a business system has in common.

A connector runs beside TRACER, from the same image, with its own settings, and does two things:
it sends what TRACER must know (``System.export``) and carries out what was decided, each action
once (``System.submit``, ``find``, ``reverse``). TRACER itself knows none of the systems.

    CONNECTOR_TOKEN                       what TRACER sends (the ``token`` in CONNECTORS)
    TRACER_URL, TRACER_TOKEN              where to send the export; the token of a connector
                                          (page Data, or: tracer token issue --role connector)
    EXPORT_EVERY_SECONDS                  default 900

What plans need and few systems have a field for. Left out, TRACER does not consider that way out,
and says so on the case. Amounts of money are in the company's currency:

    ASSUMED_SUPPLY                        how much a supplier can deliver of a product, if you buy
    ASSUMED_PRODUCTION                    how much more of a product you can make yourself
    CANCELLATION_PERCENT                  of its value, to call off a purchase not delivered yet
    TRANSFER_COST, TRANSFER_DAYS          per unit between sites, if you have several
"""

import asyncio
import hmac
import logging
from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Iterable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import batched
from typing import Annotated, Any, Final, Protocol

import httpx2
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings

ROWS_PER_REQUEST: Final = 10_000

logger = logging.getLogger(__name__)

type Row = dict[str, Any]
type End = tuple[str, str]  # type and key


class RefusedError(Exception):
    """The system said no, or would: nothing was changed, and asking again does not help.
    The message is for the person who approved the action."""


class ConnectorSettings(BaseSettings):
    connector_token: SecretStr = Field(min_length=16)
    tracer_url: str = ""
    tracer_token: SecretStr = SecretStr("")
    export_every_seconds: int = Field(default=900, ge=60)
    assumed_supply: Decimal | None = Field(default=None, gt=0)
    assumed_production: Decimal | None = Field(default=None, gt=0)
    cancellation_percent: Decimal | None = Field(default=None, ge=0, le=100)
    transfer_cost: Decimal | None = Field(default=None, ge=0)
    transfer_days: int = Field(default=1, ge=0)


class System(Protocol):
    async def export(self) -> "Export": ...

    async def submit(self, key: str, operation: str, payload: Mapping[str, str]) -> str:
        """The number of the document this key made, now or earlier."""
        ...

    async def find(self, key: str) -> str | None: ...

    async def reverse(self, key: str) -> bool:
        """False: there is nothing under this key."""
        ...


@dataclass(frozen=True, slots=True)
class Measure:
    """A unit of the other system: ``per`` of TRACER's unit. A carton of 24 is (EACH, 24)."""

    code: str
    per: Decimal = Decimal(1)

    def amount(self, quantity: float | Decimal) -> dict[str, str]:
        return {"amount": plain(Decimal(str(quantity)) * self.per), "unit": self.code}

    def back(self, amount: str) -> float:
        """TRACER's amount as this system counts it."""
        return float(Decimal(amount) / self.per)


def plain(value: Decimal) -> str:
    """Six decimals at most: finer than any price list or scale."""
    return f"{value:.6f}".rstrip("0").rstrip(".")


def longest[Owner, Place](
    operations: Iterable[tuple[Owner, Place, float]],
) -> dict[Owner, Place]:
    """Of the places where something is worked on, the one that it occupies longest."""
    times: dict[Owner, Counter[Place]] = defaultdict(Counter)
    for owner, place, time in operations:
        times[owner][place] += time or 0  # type: ignore[assignment]
    return {owner: spent.most_common(1)[0][0] for owner, spent in times.items()}


@dataclass
class Export:
    """The rows of one import, in the format of ``POST /api/v1/master-data``."""

    source_system: str
    entities: dict[End, Row] = field(default_factory=dict)
    relations: list[Row] = field(default_factory=list)
    # Type -> its relations: this export names all of these, what it leaves out is over.
    complete: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def entity(
        self, kind: str, key: str, name: str, *, aliases: Sequence[str] = (), **attributes: Any
    ) -> End:
        kept = {k: v for k, v in attributes.items() if v not in (None, False)}
        row = {"type": kind, "key": key, "name": name, "attributes": kept}
        self.entities[kind, key] = row | ({"aliases": list(aliases)} if aliases else {})
        return kind, key

    def relation(self, kind: str, source: End, target: End, **attributes: Any) -> None:
        ends = {end: {"type": t, "key": k} for end, (t, k) in (("from", source), ("to", target))}
        kept = {k: v for k, v in attributes.items() if v is not None}
        self.relations.append({"type": kind, **ends, "attributes": kept})

    def requests(self) -> Iterator[Row]:
        """Things before the links between them; and whatever is complete in one piece, because
        half a list would end the other half."""
        whole = [
            (kind, [r for (k, _), r in self.entities.items() if k == kind],
             [r for r in self.relations if r["from"]["type"] == kind and r["type"] in relations])
            for kind, relations in self.complete.items()
        ]  # fmt: skip
        whole = [w for w in whole if max(len(w[1]), len(w[2])) <= ROWS_PER_REQUEST]
        if missing := self.complete.keys() - {kind for kind, _, _ in whole}:
            logger.warning("too many rows to say what is over: %s", ", ".join(sorted(missing)))
        apart = {id(row) for _, entities, relations in whole for row in (*entities, *relations)}
        things = [r for r in self.entities.values() if id(r) not in apart]
        links = [r for r in self.relations if id(r) not in apart]
        for part in batched(things, ROWS_PER_REQUEST):
            yield self._request(part, [])
        # The things of complete lists first: links go in every direction.
        for _, entities, _ in whole:
            if entities:
                yield self._request(entities, [])
        for part in batched(links, ROWS_PER_REQUEST):
            yield self._request([], part)
        for kind, entities, relations in whole:
            complete = {"type": kind, "relations": self.complete[kind]}
            yield self._request(entities, relations) | {"complete": [complete]}

    def _request(self, entities: Any, relations: Any) -> Row:
        return {
            "source_system": self.source_system,
            "entities": list(entities),
            "relations": list(relations),
        }


class OperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(min_length=1, max_length=100)
    payload: dict[str, str]


def create_app(
    name: str, system: System, client: httpx2.AsyncClient, settings: ConnectorSettings
) -> FastAPI:
    """``client``: the connection to the system, closed with the app."""
    expected = f"Bearer {settings.connector_token.get_secret_value()}".encode()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logging.basicConfig(level=logging.INFO)
        sender = asyncio.create_task(_keep_sending(settings, system))
        yield
        sender.cancel()
        await client.aclose()

    app = FastAPI(title=f"TRACER connector for {name}", lifespan=lifespan)

    @app.exception_handler(RefusedError)
    async def refused(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, 422)

    @app.exception_handler(httpx2.ConnectError)
    @app.exception_handler(httpx2.ConnectTimeout)
    async def unreachable(_: Request, __: Exception) -> JSONResponse:
        return JSONResponse({"detail": f"{name} cannot be reached"}, 503)

    def authorise(authorization: Annotated[str, Header()] = "") -> None:
        if not hmac.compare_digest(authorization.encode(), expected):
            raise HTTPException(401, "unknown token")

    secured = [Depends(authorise)]

    @app.post("/operations", dependencies=secured)
    async def submit(
        body: OperationRequest, idempotency_key: Annotated[str, Header(min_length=8)]
    ) -> dict[str, str]:
        return {"reference": await system.submit(idempotency_key, body.operation, body.payload)}

    @app.get("/operations/{key}", dependencies=secured)
    async def find(key: str) -> dict[str, str]:
        if (reference := await system.find(key)) is None:
            raise HTTPException(404, "unknown key")
        return {"reference": reference}

    @app.post("/operations/{key}/reversal", dependencies=secured, status_code=204)
    async def reverse(key: str) -> Response:
        if not await system.reverse(key):
            raise HTTPException(404, "unknown key")
        return Response(status_code=204)

    @app.get("/export", dependencies=secured)
    async def show_export() -> list[Row]:
        """What would be sent now."""
        return list((await system.export()).requests())

    return app


async def _keep_sending(settings: ConnectorSettings, system: System) -> None:
    if not settings.tracer_url:
        return
    headers = {"Authorization": f"Bearer {settings.tracer_token.get_secret_value()}"}
    async with httpx2.AsyncClient(
        base_url=settings.tracer_url, headers=headers, timeout=600
    ) as tracer:
        while True:
            try:
                await send(tracer, await system.export())
            except (httpx2.HTTPError, RefusedError) as error:  # the next round tries again
                logger.warning("export failed: %s", error)
            await asyncio.sleep(settings.export_every_seconds)


async def send(tracer: httpx2.AsyncClient, export: Export) -> None:
    for request in export.requests():
        response = await tracer.post("/api/v1/master-data", json=request)
        response.raise_for_status()
        logger.info("sent: %s", response.json())
