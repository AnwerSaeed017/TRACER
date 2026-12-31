"""A company nobody has heard of brings its own exports and gets its first plan carried out.

Twelve invented companies tell the same story in their own way of writing. If anything of a country
were built into the code, or a comma read as a point, one of them would get another plan.
"""

import re
from decimal import Decimal
from typing import Any

import pytest

from tests.buyers import BUYERS, GERMANY, PAKISTAN, Buyer
from tests.world import Api
from tracer.modules.governance.domain.access import Role

pytestmark = pytest.mark.integration

ORDER_OF_IMPORT = (
    "products", "sites", "suppliers", "stock", "purchase_orders", "sales_orders", "supplier_prices",
)  # fmt: skip


async def onboard(api: Api, admin: str, buyer: Buyer) -> None:
    """What the web page does, for every table."""
    await api.call(admin, "PATCH", "/api/v1/policy", json=rules_of(buyer))
    for table in ORDER_OF_IMPORT:
        seen = await look(api, admin, buyer.file(table))
        assert seen["table"] == table
        body = {"source_system": "erp", "table": table, "mapping": seen["mapping"]}
        path = f"/api/v1/tables/files/{seen['file_id']}"
        preview = await api.call(admin, "POST", f"{path}/preview", json=body)
        words = preview["read"]["unknown_words"]
        meanings = {buyer.words["<piece>"]: "EACH", buyer.words["<open>"]: "planned",
                    buyer.words["<sent>"]: "in_transit"}  # fmt: skip
        for reads, field in (("unit", "units"), ("status", "statuses")):
            body["mapping"][field] = {w: meanings[w] for w in words.get(reads, ())}
        done = await api.call(admin, "POST", f"{path}/import", json=body)
        assert done["read"]["problems"] == [], (buyer.country, table)
        assert done["report"]["problems"] == [], (buyer.country, table)
        assert done["read"]["used"] == done["read"]["lines"]


def rules_of(buyer: Buyer) -> dict[str, Any]:
    return {
        "currency": buyer.currency,
        "time_zone": buyer.time_zone,
        "default_penalty_per_day": buyer.money("100"),
        "approval_limits": {"approver": buyer.money("25000"), "admin": None},
        "dual_approval_above": None,
        "exchange_rates": {},
    }


async def look(api: Api, admin: str, content: bytes, **more: str) -> Any:
    return await api.call(
        admin, "POST", "/api/v1/tables/files", params={"source": "erp", **more}, content=content
    )


def told(analysis: dict[str, Any], rate: Decimal) -> list[Any]:
    """The plan without names and currency: what is done, with how much, for what money."""
    proposal = analysis["proposal"]
    amounts = [re.search(r"\d+", a["description"]) for a in proposal["actions"]]
    return [
        *(
            (a["parameters"]["operation"], amount and amount[0])
            for a, amount in zip(proposal["actions"], amounts, strict=True)
        ),
        ("spend", Decimal(proposal["spend"]["amount"]) / rate),
        ("expected cost", round(Decimal(proposal["expected_total"]["amount"]) / rate, 2)),
    ]


@pytest.mark.parametrize("buyer", BUYERS, ids=lambda b: b.country)
async def test_from_the_first_file_to_a_plan_carried_out(new_api: Api, buyer: Buyer) -> None:
    api, world = new_api, new_api.world
    admin = await api.token(Role.ADMIN, "Amal")
    await onboard(api, admin, buyer)

    case = await world.email(
        "Delay of 4500012345", "Purchase order 4500012345 is delayed by 10 days."
    )
    analysis = await world.analysis(case)
    late = {o["label"]: o["late_days"] for o in analysis["impact"]["orders"]}
    # 150 pumps are due on the 12th and 30 are here; the others come on the 19th, not the 9th.
    # The 1,200 valves of 80003 come from 1,250 in stock, and 80002 has time.
    assert late == {"80001": 7, "80002": 0, "80003": 0}
    assert analysis["situation"]["gaps"] == []

    plan = told(analysis, buyer.rate)
    assert plan[0] == ("transfer_stock", "50")  # 60 in the other warehouse, 10 are kept there
    assert plan[1] == ("create_purchase_order", "70")
    # 50 x 4.50 + 70 x 132, and nobody is late any more.
    assert plan[2:] == [("spend", Decimal(9465)), ("expected cost", Decimal(9465))]
    assert analysis["proposal"]["spend"]["currency"] == buyer.currency

    await world.approve(case)
    done = [operation for operation, undone in await world.operations() if not undone]
    assert done == [operation for operation, _ in plan[:2]]


async def test_the_next_files_come_from_a_nightly_job(new_api: Api) -> None:
    api = new_api
    admin = await api.token(Role.ADMIN, "Amal")
    await onboard(api, admin, PAKISTAN)
    token = (await api.call(admin, "POST", "/api/v1/connections", expect=201,
                            json={"name": "Tally export"}))["token"]  # fmt: skip
    stock = "/api/v1/tables/erp/stock"
    file = PAKISTAN.file("stock")

    again = await api.call(token, "PUT", stock, content=file)
    assert again["report"]["created"] == again["report"]["updated"] == 0

    # Tonight one lot is gone and another one smaller.
    title, heads, first, _, third = file.decode().splitlines()
    tonight = "\n".join([title, heads, first.replace(",30,", ",25,"), third]).encode()
    changed = await api.call(token, "PUT", stock, content=tonight)
    assert (changed["report"]["updated"], changed["report"]["ended"]) == (1, 1)
    known = {t["key"]: t for t in await api.call(token, "GET", "/api/v1/tables")}
    assert (known["stock"]["known"], known["purchase_orders"]["known"]) == (2, 2)
    assert known["stock"]["mappings"][0]["version"] == 1  # the same mapping is not a new version
    assert known["stock"]["as_of"]
    assert known["suppliers"]["as_of"] is None

    problem = await api.call(token, "PUT", "/api/v1/tables/erp/recipes", content=b"a,b\n1,2\n",
                             expect=404)  # fmt: skip
    assert "import it once" in problem["detail"]

    # It brings data in. It decides nothing, changes no rules and opens no doors.
    await api.call(token, "PATCH", "/api/v1/policy", json={"horizon_days": 30}, expect=403)
    await api.call(token, "POST", "/api/v1/connections", json={"name": "x"}, expect=403)
    await api.call(token, "POST", "/api/v1/tables/files", params={"source": "erp"}, content=file,
                   expect=403)  # fmt: skip
    [connection] = await api.call(admin, "GET", "/api/v1/connections")
    await api.call(admin, "DELETE", f"/api/v1/connections/{connection['id']}", expect=204)
    await api.call(token, "PUT", stock, content=file, expect=401)


async def test_half_a_file_does_not_end_the_other_half(new_api: Api) -> None:
    api = new_api
    admin = await api.token(Role.ADMIN, "Amal")

    def orders(count: int) -> bytes:
        lines = [f"SO{i},P1,5,2027-01-{i % 28 + 1:02}" for i in range(count)]
        return "\n".join(["Order No,Item,Qty,Due Date", *lines]).encode()

    seen = await look(api, admin, orders(60))
    body = {"source_system": "erp", "table": "sales_orders", "mapping": seen["mapping"]}
    await api.call(admin, "POST", f"/api/v1/tables/files/{seen['file_id']}/import", json=body)
    path = "/api/v1/tables/erp/sales_orders"

    problem = await api.call(admin, "PUT", path, content=orders(10), expect=409)
    assert "would end 50 of 60" in problem["detail"]
    known = {t["key"]: t["known"] for t in await api.call(admin, "GET", "/api/v1/tables")}
    assert known["sales_orders"] == 60
    # A person who looks at it is told the same number, and may go ahead.
    half = await look(api, admin, orders(10))
    preview = await api.call(
        admin, "POST", f"/api/v1/tables/files/{half['file_id']}/preview", json=body
    )
    assert (preview["ends"], preview["of"]) == (50, 60)
    done = await api.call(admin, "PUT", path, content=orders(10), params={"ends_most": "true"})
    assert done["report"]["ended"] == 50


async def test_a_file_and_its_mapping_belong_to_one_company(new_api: Api) -> None:
    api = new_api
    admin = await api.token(Role.ADMIN, "Amal")
    other = await api.world.container.access.create_tenant("Somebody else")
    stranger = await api.token(Role.ADMIN, "Eve", other.id)
    seen = await look(api, admin, GERMANY.file("stock"))
    body = {"source_system": "erp", "table": "stock", "mapping": seen["mapping"]}
    path = f"/api/v1/tables/files/{seen['file_id']}"
    await api.call(stranger, "POST", f"{path}/preview", json=body, expect=404)
    await api.call(admin, "POST", f"{path}/preview", json=body)

    wrong = {**body, "mapping": {**body["mapping"], "columns": {"product": "Material"}}}
    problem = await api.call(admin, "POST", f"{path}/import", json=wrong, expect=422)
    assert "“Warehouse” is needed" in problem["detail"]


async def test_a_new_currency_needs_new_amounts(new_api: Api) -> None:
    api = new_api
    admin = await api.token(Role.ADMIN, "Amal")
    problem = await api.call(admin, "PATCH", "/api/v1/policy", json={"currency": "PKR"}, expect=422)
    assert "approval_limits" in problem["detail"]
    await api.call(admin, "PATCH", "/api/v1/policy", json={"time_zone": "Mars/Base"}, expect=422)
    changed = await api.call(admin, "PATCH", "/api/v1/policy", json=rules_of(PAKISTAN))
    assert changed["settings"]["currency"] == "PKR"
