"""A tenant's policy: the numbers and limits that differ per customer, versioned.

Nothing here is code a customer could change: only data, validated on the way in. Every decision
records the policy version it was made under.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from decimal import Decimal
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tracer.modules.governance.domain.access import PermissionDeniedError, Role
from tracer.shared.errors import InvalidValueError
from tracer.shared.guards import to_decimal
from tracer.shared.money import Money

MAX_SCENARIOS: Final = 6
_IN_CURRENCY: Final = frozenset(
    {"default_penalty_per_day", "approval_limits", "dual_approval_above", "exchange_rates"}
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Policy:
    currency: str = "USD"
    time_zone: str = "UTC"  # whose days "due 5 January" means
    # (name, weight in percent, days added to the estimated delay, days a new purchase comes later
    # than its supplier says)
    scenarios: tuple[tuple[str, int, int, int], ...] = (
        ("clears early", 20, -2, 0),
        ("as estimated", 50, 0, 0),
        ("lasts longer", 30, 5, 2),
    )
    # Used, and shown as an assumption, when a report does not say how long it will last.
    assumed_delay_days: Mapping[str, int] = field(
        default_factory=lambda: {
            "shipment_delay": 5,
            "port_congestion": 7,
            "supplier_failure": 21,
            "capacity_shortage": 10,
            "quality_issue": 14,
            "other": 5,
        }
    )
    # What a late day costs when an order does not say. A management weight, not a contract.
    default_penalty_per_day: Decimal = Decimal(100)
    horizon_days: int = 60
    # Largest spend a role may approve alone. None: no limit. A missing role: nothing.
    approval_limits: Mapping[str, Decimal | None] = field(
        default_factory=lambda: {"approver": Decimal(25_000), "admin": None}
    )
    # Above this spend two different people must approve. None: never.
    dual_approval_above: Decimal | None = Decimal(10_000)
    plan_valid_hours: int = 24  # after this the data behind a plan is considered stale
    exchange_rates: Mapping[str, Decimal] = field(default_factory=dict)  # 1 unit -> currency

    def __post_init__(self) -> None:
        Money.zero(self.currency)  # validates the code
        try:
            self.zone  # noqa: B018
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise InvalidValueError(
                f"“{self.time_zone}” is not a time zone; use a name like Asia/Karachi"
            ) from None
        if not 1 <= len(self.scenarios) <= MAX_SCENARIOS:
            raise InvalidValueError(f"a policy has 1 to {MAX_SCENARIOS} scenarios")
        if sum(s[1] for s in self.scenarios) != 100 or any(s[1] <= 0 for s in self.scenarios):
            raise InvalidValueError("scenario weights must be positive and add up to 100")
        if any(abs(s[2]) > 365 or not 0 <= s[3] <= 365 for s in self.scenarios):
            raise InvalidValueError(
                "a scenario must stay within a year, and a purchase is not early"
            )
        if not 1 <= self.horizon_days <= 365 or not 1 <= self.plan_valid_hours <= 24 * 30:
            raise InvalidValueError("horizon_days must be 1 to 365, plan_valid_hours 1 to 720")
        if any(not 0 <= d <= self.horizon_days for d in self.assumed_delay_days.values()):
            raise InvalidValueError("an assumed delay must be between 0 and the horizon")
        if unknown := self.approval_limits.keys() - {r.value for r in Role}:
            raise InvalidValueError(f"approval limits name unknown roles: {sorted(unknown)}")
        amounts = [self.default_penalty_per_day, self.dual_approval_above]
        amounts += self.approval_limits.values()
        if self.default_penalty_per_day is None or any(a is not None and a < 0 for a in amounts):
            raise InvalidValueError("amounts in a policy must be zero or more")
        if any(rate <= 0 for rate in self.exchange_rates.values()):
            raise InvalidValueError("exchange rates must be positive")

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.time_zone)

    def changed(self, changes: Mapping[str, Any]) -> "Policy":
        """This policy with some settings replaced. Amounts are in its currency: with a new one,
        25,000 would mean something else, so every amount is stated again."""
        if changes.get("currency", self.currency) != self.currency and (
            missing := _IN_CURRENCY - changes.keys()
        ):
            raise InvalidValueError(
                f"a new currency changes what every amount means: also state {sorted(missing)}"
            )
        return Policy.from_json({**self.to_json(), **changes})

    # ---------------------------------------------------------------- decisions

    def approvals_needed(self, spend: Money, role: Role) -> int:
        """How many different people must approve this spend; refuses if ``role`` may not."""
        limit = self.approval_limits.get(role.value, Decimal(0))
        if limit is not None and self.to_base(spend).amount > limit:
            raise PermissionDeniedError(
                f"{role} may approve up to {limit} {self.currency}; this plan costs {spend}"
            )
        above = self.dual_approval_above
        return 2 if above is not None and self.to_base(spend).amount > above else 1

    def to_base(self, amount: Money) -> Money:
        if amount.currency == self.currency:
            return amount
        rate = self.exchange_rates.get(amount.currency)
        if rate is None:
            raise InvalidValueError(
                f"the policy has no exchange rate from {amount.currency} to {self.currency}"
            )
        return Money(amount.amount * rate, self.currency)

    # ----------------------------------------------------------------- storage

    def to_json(self) -> dict[str, Any]:
        def plain(value: Any) -> Any:
            if isinstance(value, Decimal):
                return str(value)
            if isinstance(value, Mapping):
                return {k: plain(v) for k, v in value.items()}
            if isinstance(value, tuple):
                return [plain(v) for v in value]
            return value

        return {f.name: plain(getattr(self, f.name)) for f in fields(self)}

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Policy":
        """Missing settings take their defaults; unknown ones are refused, not ignored."""
        known = {f.name for f in fields(cls)}
        if unknown := data.keys() - known:
            raise InvalidValueError(f"unknown policy settings: {sorted(unknown)}")
        values = dict(data)

        def amount(value: Any) -> Decimal | None:
            return None if value is None else to_decimal(value, "amount")

        try:
            if "scenarios" in values:
                values["scenarios"] = tuple(  # versions from before 2027 say nothing of purchases
                    (str(name), int(percent), int(days), int(purchase[0]) if purchase else 0)
                    for name, percent, days, *purchase in values["scenarios"]
                )
            for name in ("default_penalty_per_day", "dual_approval_above"):
                if name in values:
                    values[name] = amount(values[name])
            for name in ("approval_limits", "exchange_rates"):
                if name in values:
                    values[name] = {str(k): amount(v) for k, v in values[name].items()}
            return cls(**values)
        except InvalidValueError:
            raise
        except (TypeError, AttributeError, ValueError) as error:
            raise InvalidValueError(f"malformed policy: {error}") from None
