"""What the trials with real business systems share: asking a connector for something twice, and one
case from the export to the documents. Each system then says whether its own data is right."""

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx2

from tests.deployment import Tracer, say


def expect(condition: bool, what: str) -> None:
    if not condition:
        raise RuntimeError(f"not as expected: {what}")
    say(f"  ok: {what}")


class Connector:
    """Asks for everything twice, as after a lost answer."""

    def __init__(self, client: httpx2.AsyncClient) -> None:
        self.client = client

    async def ask(self, key: str, operation: str, **payload: str) -> httpx2.Response:
        body = {"operation": operation, "payload": payload}
        headers = {"Idempotency-Key": key}
        answers = [
            await self.client.post("/operations", json=body, headers=headers) for _ in range(2)
        ]
        if answers[0].json() != answers[1].json():
            raise RuntimeError(f"{operation}: two answers for one key")
        return answers[0]

    async def undo(self, key: str) -> None:
        for _ in range(2):
            (await self.client.post(f"/operations/{key}/reversal")).raise_for_status()


async def exported(connector: Connector, product: str, production: str) -> None:
    """What is made knows the machine it needs, and so does what is planned."""
    parts = (await connector.client.get("/export")).raise_for_status().json()
    links = [r for part in parts for r in part["relations"] if r["type"] == "OCCUPIES"]
    found = {(r["from"]["key"], r["to"]["key"]) for r in links}
    expect({product, production} <= {key for key, _ in found}, f"machines are known: {found}")


async def full_case(
    tracer: Tracer, connector: Connector, late: str, expected: set[str]
) -> list[str]:
    """From the export to the numbers of the documents. ``expected``: what the plan has to do."""
    parts = (await connector.client.get("/export")).raise_for_status().json()
    reports = [await tracer.call("import", "POST", "/master-data", json=part) for part in parts]
    problems = [p for r in reports for p in r["problems"]]
    expect(not problems, f"export understood: {sum(r['created'] for r in reports)} new {problems}")
    summary = f"{late} is delayed by 20 days ({uuid4().hex[:6]})"
    now = datetime.now(UTC)
    await tracer.call(
        "report", "POST", "/reports",
        json={
            "kind": "shipment_delay", "summary": summary, "references": {"shipments": [late]},
            "impact_start": now.isoformat(), "impact_end": (now + timedelta(days=20)).isoformat(),
        },
        headers={"Idempotency-Key": str(uuid4())},
    )  # fmt: skip
    case = await tracer.wait(summary, lambda c: c["needs"] == "decision")
    detail = await tracer.call("case", "GET", f"/cases/{case['id']}")
    [option] = [o for o in detail["analysis"]["options"]["items"] if o["recommended"]]
    actions = [a["description"] for a in option["actions"]]
    say("  the plan: " + "; ".join(actions))
    expect(expected <= {a.split()[0] for a in actions}, f"it does {sorted(expected)}")
    await tracer.call(
        "approve", "POST", f"/cases/{case['id']}/approve",
        json={"fingerprint": detail["plan"]["fingerprint"]},
    )  # fmt: skip
    await tracer.wait(summary, lambda c: c["status"] == "resolved", show="closed")
    detail = await tracer.call("case", "GET", f"/cases/{case['id']}")
    references = [a["reference"] for a in detail["attempts"]]
    expect(len(references) == len(actions) and all(references), f"documents: {references}")
    return references


type Trial = Callable[[httpx2.AsyncClient, Connector, Tracer], Awaitable[None]]


def run(trial: Trial) -> None:
    async def connected() -> None:
        def at(name: str, token: str = "", timeout: int = 90) -> httpx2.AsyncClient:
            headers = {"Authorization": f"Bearer {os.environ[token]}"} if token else {}
            return httpx2.AsyncClient(base_url=os.environ[name], headers=headers, timeout=timeout)

        async with (
            at("ERP_URL") as erp,
            at("CONNECTOR_URL", "CONNECTOR_TOKEN") as connector,
            at("TRACER_URL", "TRACER_TOKEN") as tracer,
        ):
            await trial(erp, Connector(connector), Tracer(tracer))
        say("done")

    try:
        asyncio.run(connected())
    except (RuntimeError, httpx2.HTTPError) as error:
        sys.exit(f"FAILED: {error}")
