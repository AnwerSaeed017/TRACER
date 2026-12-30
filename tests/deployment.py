"""Try a running installation from outside, the way a customer's people and systems use it.

    TRACER_URL=... TRACER_TOKEN=<approver> uv run python -m tests.deployment story
        the demo company: report, plan, approve, carried out, closed

    TRACER_URL=... TRACER_TOKEN=<admin of an empty tenant> uv run python -m tests.deployment load
        [--orders 4000] [--users 50] [--cases 12]
        import a large company, then report disruptions while people read; prints latencies

Both exit with 1 if something did not work.
"""

import argparse
import asyncio
import os
import random
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import batched, count
from typing import Any, Final
from uuid import uuid4

import httpx2

PATIENCE_SECONDS: Final = 60
type Json = dict[str, Any]


def say(text: str) -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


class Tracer:
    def __init__(self, client: httpx2.AsyncClient) -> None:
        self._client = client
        self.milliseconds: dict[str, list[float]] = {}
        self.failures: Counter[str] = Counter()

    async def call(self, name: str, method: str, path: str, **kwargs: Any) -> Any:
        started = time.perf_counter()
        response = await self._client.request(method, f"/api/v1{path}", **kwargs)
        self.milliseconds.setdefault(name, []).append((time.perf_counter() - started) * 1000)
        if response.is_error:
            self.failures[f"{name} {response.status_code}"] += 1
            raise RuntimeError(f"{name}: {response.status_code} {response.text[:300]}")
        return response.json()

    async def report(self, kind: str, summary: str, **references: list[str]) -> None:
        await self.call(
            "report", "POST", "/reports",
            json={"kind": kind, "summary": summary, "references": references},
            headers={"Idempotency-Key": str(uuid4())},
        )  # fmt: skip

    async def wait(self, summary: str, ready: Callable[[Json], bool], show: str = "open") -> Json:
        deadline = time.monotonic() + PATIENCE_SECONDS
        while time.monotonic() < deadline:
            page = await self.call("queue", "GET", "/cases", params={"show": show, "limit": 100})
            for case in page["items"]:
                if case["summary"] != summary:
                    continue
                if ready(case):
                    return dict(case)
                if case["run"] == "failed" or case["needs"] in ("attention", "by_hand"):
                    raise RuntimeError(f"a person has to look ({case['needs']}): {case['summary']}")
            await asyncio.sleep(0.5)
        raise RuntimeError(f"nothing after {PATIENCE_SECONDS} s: {summary}")


async def story(tracer: Tracer) -> None:
    summary = f"Port of Karachi congested, vessels wait ({uuid4().hex[:6]})"
    await tracer.report("port_congestion", summary, ports=["PORT-KHI"])
    case = await tracer.wait(summary, lambda c: c["needs"] == "decision")
    say(f"planned: {case['late_orders']} orders late if nobody acts; proposal {case['proposal']}")
    detail = await tracer.call("case", "GET", f"/cases/{case['id']}")
    plan = detail["plan"]
    await tracer.call(
        "approve", "POST", f"/cases/{case['id']}/approve", json={"fingerprint": plan["fingerprint"]}
    )
    await tracer.wait(summary, lambda c: c["status"] == "resolved", show="closed")
    detail = await tracer.call("case", "GET", f"/cases/{case['id']}")
    attempts = detail["attempts"]
    if not attempts or any(a["status"] != "committed" or not a["reference"] for a in attempts):
        raise RuntimeError(f"not everything was carried out: {attempts}")
    say(
        f"carried out: {len(attempts)} actions, each with a document number of the ERP; case closed"
    )


# ------------------------------------------------------------------------------- load


def company(orders: int, now: datetime, rng: random.Random) -> tuple[list[Json], list[Json]]:
    """A distributor: one shipment for five orders, one product for ten, forty ports."""
    entities: list[Json] = []
    relations: list[Json] = []

    def day(number: float) -> str:
        return (now + timedelta(days=number)).isoformat()

    def usd(amount: int) -> Json:
        return {"amount": str(amount), "currency": "USD"}

    def each(amount: int) -> Json:
        return {"quantity": {"amount": str(amount), "unit": "EACH"}}

    def entity(kind: str, key: str, **attributes: Any) -> tuple[str, str]:
        entities.append({"type": kind, "key": key, "name": key, "attributes": attributes})
        return kind, key

    def relation(kind: str, a: tuple[str, str], b: tuple[str, str], **attributes: Any) -> None:
        ends = [{"type": t, "key": k} for t, k in (a, b)]
        relations.append({"type": kind, "from": ends[0], "to": ends[1], "attributes": attributes})

    sites = [entity("WAREHOUSE", f"WH-{n:02}") for n in range(8)]
    ports = [entity("PORT", f"PORT-{n:02}") for n in range(40)]
    suppliers = [entity("SUPPLIER", f"SUP-{n:03}") for n in range(max(5, orders // 40))]
    customers = [entity("CUSTOMER", f"CUS-{n:04}") for n in range(max(5, orders // 10))]
    products = [
        entity("PRODUCT", f"SKU-{n:04}", unit_of_measure="EACH") for n in range(orders // 10)
    ]
    for n, product in enumerate(products):
        relation(
            "SUPPLIES", rng.choice(suppliers), product,
            unit_price=usd(rng.randint(20, 200)), lead_time_days=rng.randint(5, 40),
            available_quantity=each(500)["quantity"], minimum_order=each(20)["quantity"],
        )  # fmt: skip
        lot = entity("INVENTORY_LOT", f"LOT-{n:04}")
        relation("LOT_OF", lot, product, **each(rng.randint(1, 80)))
        relation("STORED_AT", lot, rng.choice(sites))
    for n in range(orders // 5):
        arrives = day(rng.randint(1, 25))
        shipment = entity(
            "SHIPMENT", f"SHIP-{n:04}", status="in_transit", planned_arrival=arrives,
            expected_arrival=arrives, expedite_cost=usd(rng.randint(200, 3000)),
            expedite_days_saved=rng.randint(2, 6),
        )  # fmt: skip
        relation("SENT_BY", shipment, rng.choice(suppliers))
        relation("PASSES_THROUGH", shipment, rng.choice(ports))
        relation("DESTINED_FOR", shipment, rng.choice(sites))
        for product in rng.sample(products, 2):
            relation("CARRIES", shipment, product, **each(rng.randint(40, 200)))
    for n in range(orders):
        order = entity(
            "CUSTOMER_ORDER", f"ORD-{n:05}", status="open", promised_date=day(rng.randint(3, 40)),
            late_penalty_per_day=usd(rng.randint(20, 500)),
        )  # fmt: skip
        relation("PLACED_BY", order, rng.choice(customers))
        relation("FULFILLED_FROM", order, rng.choice(sites))
        relation("REQUIRES", order, rng.choice(products), **each(rng.randint(5, 40)))
    return entities, relations


async def _import(tracer: Tracer, entities: list[Json], relations: list[Json]) -> None:
    for rows, field in ((entities, "entities"), (relations, "relations")):
        for part in batched(rows, 2000):
            body = {"source_system": "erp", "entities": [], "relations": [], field: list(part)}
            report = await tracer.call("import 2000 rows", "POST", "/master-data", json=body)
            if report["rejected"]:
                raise RuntimeError(f"rejected rows: {report['problems'][:3]}")


async def load(tracer: Tracer, orders: int, users: int, cases: int) -> None:
    rng = random.Random(7)  # noqa: S311  # the same company every time
    entities, relations = company(orders, datetime.now(UTC), rng)
    started = time.monotonic()
    await _import(tracer, entities, relations)
    took = time.monotonic() - started
    say(f"imported {len(entities)} things and {len(relations)} links in {took:.0f} s")

    working = True

    async def reader() -> None:
        """What the web app of one person asks for: the queue every 5 s, the open case every 10 s,
        and another case now and then."""
        await asyncio.sleep(rng.uniform(0, 5))
        case = None
        for turn in count():
            if not working:
                return
            page = await tracer.call("queue", "GET", "/cases", params={"limit": 100})
            if page["items"] and (case is None or turn % 6 == 0):
                case = rng.choice(page["items"])
            if case is not None and turn % 2 == 0:
                await tracer.call("case", "GET", f"/cases/{case['id']}")
            await asyncio.sleep(5)

    planned: list[float] = []

    async def disruption(number: int) -> None:
        summary = f"Congestion at PORT-{number:02}, vessels wait"
        begun = time.monotonic()
        await tracer.report("port_congestion", summary, ports=[f"PORT-{number:02}"])
        case = await tracer.wait(summary, lambda c: c["run"] in ("waiting", "done"))
        planned.append(time.monotonic() - begun)
        say(f"  {summary[:21]}: {case['late_orders']} late orders, {case['needs']}")

    readers = [asyncio.create_task(reader()) for _ in range(users)]
    try:
        await asyncio.gather(*(disruption(n) for n in range(cases)))
    finally:
        working = False
        done = await asyncio.gather(*readers, return_exceptions=True)
    say(
        f"{cases} disruptions reported at once, {users} people reading: planned after "
        f"{statistics.median(planned):.0f} s (median), {max(planned):.0f} s (last)"
    )
    if broken := [r for r in done if isinstance(r, BaseException)]:
        raise RuntimeError(f"{len(broken)} readers failed, the first with: {broken[0]}")


@contextmanager
def _timings(tracer: Tracer) -> Iterator[None]:
    try:
        yield
    finally:
        for name, taken in sorted(tracer.milliseconds.items()):
            p95 = sorted(taken)[int(0.95 * (len(taken) - 1))]
            say(
                f"  {name:18} {len(taken):6} calls  median {statistics.median(taken):6.0f} ms"
                f"  95% {p95:6.0f} ms  max {max(taken):6.0f} ms"
            )


async def main() -> int:
    parser = argparse.ArgumentParser(prog="tests.deployment")
    parser.add_argument("what", choices=("story", "load"))
    parser.add_argument("--orders", type=int, default=4000)
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--cases", type=int, default=12)
    args = parser.parse_args()
    async with httpx2.AsyncClient(
        base_url=os.environ.get("TRACER_URL", "http://127.0.0.1:8000"),
        headers={"Authorization": f"Bearer {os.environ['TRACER_TOKEN']}"},
        timeout=120,
    ) as client:
        tracer = Tracer(client)
        try:
            with _timings(tracer):
                if args.what == "story":
                    await story(tracer)
                else:
                    await load(tracer, args.orders, args.users, args.cases)
        except RuntimeError as error:
            say(f"FAILED: {error}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
