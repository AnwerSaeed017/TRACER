"""The generic connector: any ERP or WMS behind three HTTP calls.

    POST {base}/operations                 Idempotency-Key: <key>   {"operation", "payload"}
                                           -> 200/201 {"reference": "..."}
    GET  {base}/operations/{key}           -> 200 {"reference": "..."} | 404
    POST {base}/operations/{key}/reversal  -> 200/204

A customer's integration layer (an SAP CPI flow, a Dynamics plugin, a small service) implements
these three and nothing in TRACER changes. What an HTTP answer means for "did it happen?":

    2xx                          it happened
    could not connect, 429, 503  it did not happen; try again
    other 4xx                    it did not happen and will not
    timeout, broken connection,
    other 5xx                    nobody knows
"""

from collections.abc import Mapping
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Final

import httpx2

from tracer.modules.execution.application.plan_executor import ActionRefusedError, NoAnswerError
from tracer.modules.execution.domain.values import TargetSystem
from tracer.shared.identifiers import TenantId

_NOT_APPLIED: Final = {HTTPStatus.TOO_MANY_REQUESTS, HTTPStatus.SERVICE_UNAVAILABLE}
_MAX_REASON: Final = 300


@dataclass(frozen=True, slots=True)
class Endpoint:
    base_url: str
    token: str

    def __repr__(self) -> str:  # never print the token
        return f"Endpoint({self.base_url!r})"


class HttpConnector:
    def __init__(
        self,
        client: httpx2.AsyncClient,
        endpoints: Mapping[tuple[TenantId, TargetSystem], Endpoint],
    ) -> None:
        self._client = client
        self._endpoints = endpoints

    def connected(self, tenant_id: TenantId) -> bool:
        return any(tenant == tenant_id for tenant, _ in self._endpoints)

    async def submit(
        self,
        tenant_id: TenantId,
        target: TargetSystem,
        key: str,
        operation: str,
        payload: Mapping[str, Any],
    ) -> str:
        response = await self._send(
            tenant_id,
            target,
            "POST",
            "/operations",
            headers={"Idempotency-Key": key},
            json={"operation": operation, "payload": dict(payload)},
        )
        return _reference(response)

    async def find(self, tenant_id: TenantId, target: TargetSystem, key: str) -> str | None:
        response = await self._send(
            tenant_id, target, "GET", f"/operations/{key}", allow_missing=True
        )
        return None if response.status_code == HTTPStatus.NOT_FOUND else _reference(response)

    async def reverse(self, tenant_id: TenantId, target: TargetSystem, key: str) -> None:
        await self._send(tenant_id, target, "POST", f"/operations/{key}/reversal")

    async def _send(
        self,
        tenant_id: TenantId,
        target: TargetSystem,
        method: str,
        path: str,
        *,
        allow_missing: bool = False,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
    ) -> httpx2.Response:
        endpoint = self._endpoints.get((tenant_id, target))
        if endpoint is None:
            raise ActionRefusedError(f"no {target} is connected for this tenant", retryable=False)
        try:
            response = await self._client.request(
                method,
                endpoint.base_url.rstrip("/") + path,
                headers={"Authorization": f"Bearer {endpoint.token}", **(headers or {})},
                json=json,
            )
        except (httpx2.ConnectError, httpx2.ConnectTimeout):
            raise ActionRefusedError(f"{target} cannot be reached", retryable=True) from None
        except httpx2.HTTPError as error:
            raise NoAnswerError(f"no answer from {target} ({type(error).__name__})") from None
        status = response.status_code
        if response.is_success or (allow_missing and status == HTTPStatus.NOT_FOUND):
            return response
        if status in _NOT_APPLIED:
            raise ActionRefusedError(f"{target} is busy ({status})", retryable=True)
        if response.is_client_error:
            raise ActionRefusedError(
                f"{target} refused ({status}): {_detail(response)}", retryable=False
            )
        raise NoAnswerError(f"{target} answered {status}")


def _reference(response: httpx2.Response) -> str:
    try:
        reference = response.json()["reference"]
    except (ValueError, KeyError, TypeError):
        reference = None
    if not isinstance(reference, str) or not reference.strip():
        # It said yes without saying what: look it up rather than guess.
        raise NoAnswerError("the answer has no reference")
    return reference


def _detail(response: httpx2.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return "no reason given"
    return (
        str(body.get("detail", "no reason given"))[:_MAX_REASON] if isinstance(body, dict) else ""
    )
