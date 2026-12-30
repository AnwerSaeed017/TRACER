"""Induction: what past episodes suggest works, without mistaking luck for a rule.

For every (context, action) pair seen often enough, success with the action is compared with
success without it in the same context. A pattern becomes SUPPORTED only if

    - it was tried at least MIN_SUPPORT times,
    - Fisher's exact test, corrected for looking at many pairs (Benjamini-Hochberg), is
      significant, and
    - it still holds in the most recent episodes, which were kept out of the discovery.

Everything else stays a CANDIDATE. These are associations between what was chosen and what
happened; people chose the actions, so they are advice for a planner, never a causal claim.
"""

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

MIN_SUPPORT: Final = 5
MAX_FALSE_DISCOVERY: Final = 0.1
HOLDOUT_SHARE: Final = 0.3
_Z: Final = 1.645  # one-sided 95 %


@dataclass(frozen=True, slots=True, kw_only=True)
class Experience:
    happened_at: datetime
    context: frozenset[str]  # e.g. {"kind:port_congestion", "cause:labour_dispute"}
    actions: frozenset[str]
    succeeded: bool


class PatternStatus(StrEnum):
    CANDIDATE = "candidate"
    SUPPORTED = "supported"


@dataclass(frozen=True, slots=True, kw_only=True)
class Pattern:
    context: str
    action: str
    tried: int
    succeeded: int
    success_floor: float  # Wilson lower bound: what we can be fairly sure of
    success_without: float | None  # the same context without this action
    q_value: float
    holds_out_of_sample: bool | None  # None: not enough recent episodes to tell
    status: PatternStatus


def wilson_floor(successes: int, trials: int) -> float:
    """Lower confidence bound of a success rate. 3 of 3 is not 100 %; it is "at least 53 %"."""
    if trials == 0:
        return 0.0
    rate, z2 = successes / trials, _Z * _Z
    centre = rate + z2 / (2 * trials)
    spread = _Z * math.sqrt((rate * (1 - rate) + z2 / (4 * trials)) / trials)
    return max(0.0, (centre - spread) / (1 + z2 / trials))


def fisher_greater(a: int, b: int, c: int, d: int) -> float:
    """P(at least ``a`` successes with the action) if the action made no difference.
    a, b: successes and failures with it; c, d: without it."""
    row, column, total = a + b, a + c, a + b + c + d
    most = min(row, column)
    ways = sum(
        math.comb(column, k) * math.comb(total - column, row - k) for k in range(a, most + 1)
    )
    return ways / math.comb(total, row)


def find_patterns(experiences: Sequence[Experience]) -> tuple[Pattern, ...]:
    ordered = sorted(experiences, key=lambda e: e.happened_at)
    cut = len(ordered) - int(len(ordered) * HOLDOUT_SHARE)
    discovery, recent = _count(ordered[:cut]), _count(ordered[cut:])
    tested = [(k, t) for k, t in discovery.items() if t[0] + t[1] >= MIN_SUPPORT]
    q_values = _benjamini_hochberg([fisher_greater(*table) for _, table in tested])
    patterns = []
    for ((context, action), (a, b, c, d)), q in zip(tested, q_values, strict=True):
        later = recent.get((context, action))
        holds = None
        if later is not None and later[0] + later[1] > 0:
            holds = later[0] / (later[0] + later[1]) >= wilson_floor(a, a + b)
        patterns.append(
            Pattern(
                context=context,
                action=action,
                tried=a + b,
                succeeded=a,
                success_floor=round(wilson_floor(a, a + b), 4),
                success_without=round(c / (c + d), 4) if c + d else None,
                q_value=round(q, 6),
                holds_out_of_sample=holds,
                status=PatternStatus.SUPPORTED
                if q <= MAX_FALSE_DISCOVERY and holds is True
                else PatternStatus.CANDIDATE,
            )
        )
    patterns.sort(key=lambda p: (p.status is not PatternStatus.SUPPORTED, -p.success_floor))
    return tuple(patterns)


def _count(
    experiences: Sequence[Experience],
) -> dict[tuple[str, str], tuple[int, int, int, int]]:
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    with_action: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for e in experiences:
        for context in e.context:
            totals[context][0 if e.succeeded else 1] += 1
            for action in e.actions:
                with_action[context, action][0 if e.succeeded else 1] += 1
    return {
        (context, action): (a, b, totals[context][0] - a, totals[context][1] - b)
        for (context, action), (a, b) in with_action.items()
    }


def _benjamini_hochberg(p_values: Sequence[float]) -> list[float]:
    order = sorted(range(len(p_values)), key=lambda i: p_values[i], reverse=True)
    adjusted, smallest = [0.0] * len(p_values), 1.0
    for rank_from_last, i in enumerate(order):
        rank = len(p_values) - rank_from_last
        smallest = min(smallest, p_values[i] * len(p_values) / rank)
        adjusted[i] = smallest
    return adjusted
