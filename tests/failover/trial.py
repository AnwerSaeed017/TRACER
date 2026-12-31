"""What a person or a system sees while one database server dies and another takes over.

People keep reporting; whoever gets no answer sends the same report again, as every sender should.
One plan is approved in the last moment before the server dies. Afterwards: is every confirmed
report there, exactly once? Was the plan carried out, exactly once? How long did it take?
"""

import asyncio
import os
import subprocess
import sys
import time
from collections import Counter
from uuid import uuid4

import httpx2

from tests.deployment import Json, Tracer, say

SECONDS_BEFORE, NOTICING, REPORTERS, REPORTS_EACH = 6, 5, 4, 12


def compose(*command: str) -> str:
    return subprocess.run(  # noqa: S603
        ["docker", "compose", *command],  # noqa: S607
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip


async def report(client: httpx2.AsyncClient, summary: str, seen: Counter[str]) -> float:
    """The moment it was confirmed."""
    key, body = str(uuid4()), {
        "kind": "shipment_delay", "summary": summary, "references": {"shipments": ["SHIP-503"]},
    }  # fmt: skip
    while True:
        try:
            answer = await client.post(
                "/api/v1/reports", json=body, headers={"Idempotency-Key": key}
            )
        except httpx2.HTTPError as error:
            seen[type(error).__name__] += 1
        else:
            seen[str(answer.status_code)] += 1
            if answer.status_code == 202:
                return time.monotonic()
        await asyncio.sleep(0.5)


async def everything(tracer: Tracer) -> list[Json]:
    found: list[Json] = []
    after: dict[str, str] = {}
    while True:
        page = await tracer.call(
            "queue", "GET", "/cases", params={"show": "all", "limit": 100} | after
        )
        found += page["items"]
        if not page["next_cursor"]:
            return found
        after = {"after": page["next_cursor"]}


async def main() -> int:
    async with httpx2.AsyncClient(
        base_url=os.environ["TRACER_URL"],
        headers={"Authorization": f"Bearer {os.environ['TRACER_TOKEN']}"},
        timeout=10,
    ) as client:
        tracer, seen = Tracer(client), Counter[str]()
        await tracer.report("port_congestion", "Vessels wait", ports=["PORT-KHI"])
        planned = await tracer.wait("Vessels wait", lambda c: c["needs"] == "decision")
        case = await tracer.call("case", "GET", f"/cases/{planned['id']}")

        async def reporter(who: int) -> list[float]:
            times = []
            for n in range(REPORTS_EACH):
                times.append(await report(client, f"Late again {who}-{n}", seen))
                await asyncio.sleep(1)
            return times

        reporters = [asyncio.create_task(reporter(who)) for who in range(REPORTERS)]
        await asyncio.sleep(SECONDS_BEFORE)
        approval = {"fingerprint": case["plan"]["fingerprint"]}
        await tracer.call("approve", "POST", f"/cases/{case['id']}/approve", json=approval)
        await asyncio.to_thread(compose, "kill", "postgres")  # no goodbye: like a power cut
        died = time.monotonic()
        say("the first server is dead, right after an approval was confirmed")
        await asyncio.sleep(NOTICING)
        await asyncio.to_thread(
            compose, "exec", "-T", "standby", "psql", "-qU", "tracer", "-c", "SELECT pg_promote()"
        )
        promoted = time.monotonic()
        confirmed = sorted(t for times in await asyncio.gather(*reporters) for t in times)
        back = min(t for t in confirmed if t > promoted)
        say(f"noticed and promoted after {promoted - died:.1f} s (the trial waits {NOTICING} s)")
        say(f"the next report was confirmed {back - promoted:.1f} s after that")
        say(f"answers meanwhile: {dict(seen)}")

        await tracer.wait("Vessels wait", lambda c: c["status"] == "resolved", show="closed")
        case = await tracer.call("case", "GET", f"/cases/{case['id']}")
        done = [a["status"] for a in case["attempts"]]
        deadline, ready = time.monotonic() + 120, 0
        while time.monotonic() < deadline:
            cases = [c for c in await everything(tracer) if c["summary"].startswith("Late again")]
            ready = sum(c["needs"] is not None for c in cases)
            if ready == len(cases) == len(confirmed):
                break
            await asyncio.sleep(1)
        names = Counter(c["summary"] for c in cases)
        say(f"{len(confirmed)} reports confirmed, {len(names)} found, "
            f"{sum(names.values()) - len(names)} twice, {ready} worked on to the end")  # fmt: skip
        say(f"the approved plan: {done}")
        ok = len(names) == sum(names.values()) == len(confirmed) == ready
        ok = ok and bool(done) and set(done) == {"committed"}
        say("done" if ok else "FAILED")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
