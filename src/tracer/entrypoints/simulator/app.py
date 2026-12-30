"""A stand-in ERP/WMS for development, demos and tests. Never part of a customer installation.

It implements the connector contract (see ``execution/adapters/http_connector.py``) with memory
instead of a database, and can be told to misbehave, because the interesting part of execution is
what happens when the other system does:

    POST /faults {"fault": "lost_answer", "operation": "book_expedite", "times": 1}

    busy          503, nothing applied
    refused       422, nothing applied
    lost_answer   applied, then a 500: the caller cannot know
    not_applied   not applied, and a 500: looks exactly the same to the caller

Run: uv run uvicorn --factory tracer.entrypoints.simulator.app:create_simulator --port 8100
"""

import hmac
import os
from enum import StrEnum
from typing import Annotated, Any, Final
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

TOKEN_VARIABLE: Final = "SIMULATOR_TOKEN"  # noqa: S105


class Fault(StrEnum):
    BUSY = "busy"
    REFUSED = "refused"
    LOST_ANSWER = "lost_answer"
    NOT_APPLIED = "not_applied"


class FaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fault: Fault
    operation: str | None = None  # None: whatever comes next
    times: int = Field(default=1, ge=1, le=1000)


class OperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(min_length=1, max_length=100)
    payload: dict[str, Any]


class Applied(BaseModel):
    key: str
    reference: str
    operation: str
    payload: dict[str, Any]
    reversed: bool = False


def create_simulator(token: str | None = None) -> FastAPI:
    expected = token or os.environ.get(TOKEN_VARIABLE, "")
    if not expected:
        raise RuntimeError(f"set {TOKEN_VARIABLE} to the token TRACER will use")
    app = FastAPI(title="ERP/WMS simulator")
    applied: dict[str, Applied] = {}
    faults: list[FaultRequest] = []

    def authorise(authorization: Annotated[str, Header()] = "") -> None:
        if not hmac.compare_digest(authorization.encode(), f"Bearer {expected}".encode()):
            raise HTTPException(401, "unknown token")

    secured = [Depends(authorise)]

    def next_fault(operation: str) -> Fault | None:
        for request in faults:
            if request.operation in (None, operation):
                request.times -= 1
                if request.times == 0:
                    faults.remove(request)
                return request.fault
        return None

    @app.post("/operations", dependencies=secured)
    async def submit(
        body: OperationRequest, idempotency_key: Annotated[str, Header(min_length=8)]
    ) -> Applied:
        if idempotency_key in applied:  # the whole point of the key
            return applied[idempotency_key]
        fault = next_fault(body.operation)
        if fault is Fault.BUSY:
            raise HTTPException(503, "busy")
        if fault is Fault.REFUSED:
            raise HTTPException(422, f"{body.operation} is not possible")
        if fault is Fault.NOT_APPLIED:
            raise HTTPException(500, "internal error")
        applied[idempotency_key] = Applied(
            key=idempotency_key,
            reference=f"SIM-{uuid4().hex[:8].upper()}",
            operation=body.operation,
            payload=body.payload,
        )
        if fault is Fault.LOST_ANSWER:
            raise HTTPException(500, "internal error")
        return applied[idempotency_key]

    @app.get("/operations", dependencies=secured)
    async def everything() -> list[Applied]:
        return list(applied.values())

    @app.get("/operations/{key}", dependencies=secured)
    async def find(key: str) -> Applied:
        if key not in applied:
            raise HTTPException(404, "unknown key")
        return applied[key]

    @app.post("/operations/{key}/reversal", dependencies=secured, status_code=204)
    async def reverse(key: str) -> Response:
        if key not in applied:
            raise HTTPException(404, "unknown key")
        fault = next_fault("reversal")
        if fault is not None:
            raise HTTPException(503, "busy")
        applied[key].reversed = True
        return Response(status_code=204)

    @app.post("/faults", dependencies=secured, status_code=204)
    async def inject(request: FaultRequest) -> Response:
        faults.append(request)
        return Response(status_code=204)

    return app
