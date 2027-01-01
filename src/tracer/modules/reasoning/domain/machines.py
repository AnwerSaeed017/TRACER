"""When a machine, with its people, has time for a production.

A ``WorkCenter`` works on as many productions at once as it has ``lanes``. A production keeps it
busy from its start to its end. The rule, the same whoever asks:

- what is planned keeps its place, if its components are there in time;
- what is late, and what nobody planned, gets the first gap that is long enough: whoever has its
  components first chooses first. Nothing that is in time is pushed aside for it.

That is what happens on a shop floor if nobody re-plans it. A plan that wants another order gives
planned productions a later start (``Move``); then these rules hold for the new times.

A ``Calendar`` finds its place in the list by bisection and then passes only what is busy: with n
bookings and k places looked for, O((n + k) log n) plus the busy stretches passed. Measured in
tests/evaluation/parts.py.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from tracer.modules.reasoning.domain.network import Booking, Move, Network, Production

_ALWAYS = datetime.min.replace(tzinfo=UTC)


class Calendar:
    """How many productions are being worked on, as steps in time."""

    def __init__(self, lanes: int) -> None:
        self._lanes = lanes
        self._times = [_ALWAYS]
        self._busy = [0]  # from this time until the next; after the last: nothing is planned

    def book(self, begins: datetime, ends: datetime, by: int = 1) -> None:
        if begins >= ends:
            return
        first, last = self._step(begins), self._step(ends)
        for i in range(first, last):
            self._busy[i] += by

    def earliest(self, ready: datetime, takes: timedelta) -> datetime:
        """The first moment from ``ready`` on with room for all of ``takes``."""
        i, begins = bisect_right(self._times, ready) - 1, ready
        while takes:
            if self._busy[i] >= self._lanes:
                i += 1
                begins = self._times[i]
            elif i + 1 == len(self._times) or self._times[i + 1] - begins >= takes:
                break
            else:
                i += 1
        return begins

    def most(self, begins: datetime = _ALWAYS, ends: datetime | None = None) -> int:
        first = bisect_right(self._times, begins) - 1
        last = len(self._times) if ends is None else max(first + 1, bisect_left(self._times, ends))
        return max(self._busy[first:last])

    def _step(self, at: datetime) -> int:
        i = bisect_left(self._times, at)
        if i == len(self._times) or self._times[i] != at:
            self._times.insert(i, at)
            self._busy.insert(i, self._busy[i - 1])
        return i


@dataclass(frozen=True, slots=True)
class Slot:
    begins: datetime
    ready: datetime
    waits_for: str | None  # the machine, if the components were there earlier


class Machines:
    """Gives every production its time. Ask in the order in which they have their components."""

    def __init__(self, network: Network) -> None:
        self._now = network.now
        self._centers = {c.id: c for c in network.work_centers}
        self._calendars = calendars(network)

    def place(self, m: Production, components: Iterable[datetime]) -> Slot:
        can = max([m.starts_at, self._now, *components])
        calendar = self._calendars.get(m.uses) if m.uses else None
        if calendar is None or (m.planned and can == m.starts_at):
            return Slot(can, can + m.takes, None)
        if m.planned:
            calendar.book(m.starts_at, m.starts_at + m.takes, by=-1)
        begins = calendar.earliest(can, m.takes)
        calendar.book(begins, begins + m.takes)
        busy = self._centers[m.uses].label if m.uses and begins > can else None
        return Slot(begins, begins + m.takes, busy)


def moved(network: Network, moves: Iterable[Move]) -> tuple[Network, list[str]]:
    """The network with the new starts, and why some of them are not possible."""
    new = {m.production_id: m.starts_at for m in moves}
    if not new:
        return network, []
    problems, productions, changed = [], [], []
    for p in network.productions:
        at = new.pop(p.id, None)
        if at is None:
            productions.append(p)
        elif not p.planned or p.uses is None or at < p.starts_at:
            problems.append(f"MOVE_POSSIBLE: {p.label} cannot be given another start")
            productions.append(p)
        else:
            changed.append(replace(p, starts_at=at))
    if new:
        problems.append("MOVE_POSSIBLE: a production that should start later is no longer planned")
    result = replace(network, productions=(*productions, *changed))
    before, after = calendars(network), calendars(result)
    lanes = {c.id: c.lanes for c in network.work_centers}
    for p in changed:
        if p.uses in after and after[p.uses].most(p.starts_at, p.starts_at + p.takes) > max(
            lanes[p.uses], before[p.uses].most()
        ):
            problems.append(f"MACHINE_FREE: there is no room for {p.label} at its new time")
    return result, problems


def calendars(network: Network) -> dict[str, Calendar]:
    """As planned: what is made in this network, and everything else on the same machines."""
    found = {c.id: Calendar(c.lanes) for c in network.work_centers}
    planned = [
        Booking(m.uses, m.starts_at, m.starts_at + m.takes)
        for m in network.productions
        if m.planned and m.uses
    ]
    for b in [*network.bookings, *planned]:
        if b.work_center_id in found:
            found[b.work_center_id].book(b.begins, b.ends)
    return found
