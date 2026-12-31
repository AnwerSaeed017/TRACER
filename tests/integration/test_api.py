"""The HTTP API as the web app uses it: a case from the report to the carried-out plan, who may
do what, and that one tenant never sees another's data."""

import json
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.emails import raw_email
from tests.world import Api
from tracer.entrypoints.demo.company import SOURCE_SYSTEM
from tracer.modules.governance.domain.access import Role
from tracer.modules.ingestion.application.email_intake import InboundEmail
from tracer.platform.messaging.envelope import MessageContext

pytestmark = pytest.mark.integration

CONGESTION = {
    "kind": "port_congestion",
    "summary": "Labour strike at Karachi port, vessels wait about 7 days",
    "references": {"ports": ["PORT-KHI"]},
}


async def reported(api: Api, who: str) -> dict[str, Any]:
    """Report the congestion, let the worker run, and return the case."""
    receipt = await api.call(
        who, "POST", "/api/v1/reports", expect=202, json=CONGESTION,
        headers={"Idempotency-Key": "phone-call-1"},
    )  # fmt: skip
    assert receipt["status"] == "accepted"
    await api.world.settle()
    page = await api.call(who, "GET", "/api/v1/cases")
    case: dict[str, Any] = await api.call(who, "GET", f"/api/v1/cases/{page['items'][0]['id']}")
    return case


async def test_a_case_from_report_to_recovery(api: Api) -> None:
    planner = await api.token(Role.PLANNER, "Petra")
    approver = await api.token(Role.APPROVER, "Amir")

    case = await reported(api, planner)
    assert case["needs"] == "decision"
    assert case["analysis"]["diagnosis"]["cause"] == "labour_dispute"
    assert case["plan"]["approvals_needed"] is None  # a planner may not approve
    assert "planner" in case["plan"]["approval_note"]
    path = f"/api/v1/cases/{case['id']}"

    problem = await api.call(
        planner, "POST", f"{path}/approve", expect=403,
        json={"fingerprint": case["plan"]["fingerprint"]},
    )  # fmt: skip
    assert problem["status"] == 403

    part = case["summary"][3:12]
    [item] = (await api.call(planner, "GET", "/api/v1/cases", params={"q": part}))["items"]
    assert {k: case[k] for k in item} == item  # the list and the case never disagree
    proposal = case["analysis"]["proposal"]
    # One cost per case: the list, the page and the comparison of options say the same.
    [baseline] = [o for o in case["analysis"]["options"]["items"] if o["strategy"] == "do_nothing"]
    assert item["if_nothing"] == baseline["expected_total"]
    assert case["analysis"]["impact"]["expected_total"] == baseline["expected_total"]
    assert item["with_plan"] == proposal["expected_total"]
    nothing = await api.call(planner, "GET", "/api/v1/cases", params={"q": "100%"})
    assert nothing["items"] == []  # a percent sign is text, not a wildcard

    situation = case["analysis"]["situation"]
    flows = situation["intended"] + proposal["flows"]
    assert {flow[3] for flow in flows} | {flow[1] for flow in flows} <= set(situation["names"])
    assert {situation["names"][i] for i in situation["hit"]} >= {"SHIP-501", "SHIP-502"}

    seen = await api.call(approver, "GET", path)
    assert seen["plan"]["approvals_needed"] == 1
    approved = await api.call(
        approver, "POST", f"{path}/approve", json={"fingerprint": seen["plan"]["fingerprint"]}
    )
    assert approved["plan"]["approvals"][0]["by"] == "Amir"
    assert approved["needs"] is None  # it is about to run: "close the case" would be wrong
    await api.world.settle()

    done = await api.call(planner, "GET", path)
    assert done["status"] == "resolved"
    assert done["closure"]["outcome"] == "recovered"
    assert done["closure"]["text"].startswith("The approved plan was carried out:")
    assert {a["status"] for a in done["attempts"]} == {"committed"}
    assert [s["step"] for s in done["steps"]][-1] == "learn"
    assert (await api.call(planner, "GET", "/api/v1/cases"))["items"] == []
    closed = await api.call(planner, "GET", "/api/v1/cases", params={"show": "closed"})
    assert len(closed["items"]) == 1

    insights = await api.call(planner, "GET", "/api/v1/insights")
    assert insights["plans_carried_out"] == 1
    assert insights["late_orders_avoided"] >= 1
    assert insights["deliveries"]["delivered"] == 0

    # Weeks later the ERP reports the deliveries: one as promised, one a month too late.
    promised = {
        o["label"]: o["complete_at"] for o in case["analysis"]["proposal"]["likely"]["orders"]
    }
    late = datetime.fromisoformat(promised["ORD-102"]) + timedelta(days=30)
    arrived = {"ORD-101": promised["ORD-101"], "ORD-102": late.isoformat()}
    admin = await api.token(Role.ADMIN, "Ada")
    imported = await api.call(
        admin, "POST", "/api/v1/master-data", json={
            "source_system": SOURCE_SYSTEM,
            "entities": [
                {"type": "CUSTOMER_ORDER", "key": key, "name": key,
                 "attributes": {"status": "shipped", "delivered_at": at}}
                for key, at in arrived.items()
            ],
        },
    )  # fmt: skip
    assert imported["problems"] == []
    insights = await api.call(planner, "GET", "/api/v1/insights")
    assert (insights["deliveries"]["delivered"], insights["recent"][0]["later"]) == (2, ["ORD-102"])


async def test_replanning_with_limits_and_an_outdated_approval(api: Api) -> None:
    planner = await api.token(Role.PLANNER, "Petra")
    approver = await api.token(Role.APPROVER, "Amir")
    case = await reported(api, planner)
    path = f"/api/v1/cases/{case['id']}"

    less = Decimal(case["plan"]["cost"]["amount"]) - 1
    after = await api.call(planner, "POST", f"{path}/replan", json={"max_spend": str(less)})
    assert Decimal(after["plan"]["cost"]["amount"]) <= less
    assert after["plan"]["fingerprint"] != case["plan"]["fingerprint"]

    # The approver still looks at the old plan: refused, nothing is approved by accident.
    await api.call(
        approver, "POST", f"{path}/approve", expect=409,
        json={"fingerprint": case["plan"]["fingerprint"]},
    )  # fmt: skip

    rejected = await api.call(
        approver, "POST", f"{path}/reject", json={"reason": "the hospital must come first"}
    )
    assert rejected["needs"] == "new_plan"
    [item] = (await api.call(planner, "GET", "/api/v1/cases"))["items"]
    assert item["needs"] == "new_plan"

    await api.call(planner, "POST", f"{path}/dismiss", json={"reason": "handled by phone"})
    await api.world.settle()
    assert (await api.call(planner, "GET", path))["closure"]["text"] == "handled by phone"


async def test_a_report_about_nothing_known_is_not_an_all_clear(api: Api) -> None:
    planner = await api.token(Role.PLANNER, "Petra")
    await api.call(
        planner, "POST", "/api/v1/reports", expect=202,
        json={"kind": "other", "summary": "Something is wrong somewhere"},
        headers={"Idempotency-Key": "phone-call-2"},
    )  # fmt: skip
    await api.world.settle()
    [item] = (await api.call(planner, "GET", "/api/v1/cases"))["items"]
    assert item["needs"] == "affected"
    assert (item["late_orders"], item["if_nothing"]) == (None, None)

    path = f"/api/v1/cases/{item['id']}/affected"
    harbour = {"things": [{"type": "PORT", "key": "PORT-KHI"}]}
    viewer = await api.token(Role.VIEWER, "Vera")
    await api.call(viewer, "POST", path, expect=403, json=harbour)
    unknown = {"things": [{"type": "PORT", "key": "PORT-NOWHERE"}]}
    problem = await api.call(planner, "POST", path, expect=409, json=unknown)
    assert "'PORT-NOWHERE' (port) is not in the master data" in problem["detail"]
    await api.call(planner, "POST", path, expect=422, json={"things": []})

    case = await api.call(planner, "POST", path, json=harbour)
    assert case["needs"] == "decision"
    assert case["late_orders"] > 0
    assert case["mentions"] == harbour["things"]


async def test_a_report_sent_twice_is_one_report(api: Api) -> None:
    planner = await api.token(Role.PLANNER, "Petra")
    send: dict[str, Any] = {
        "json": CONGESTION,
        "headers": {"Idempotency-Key": "double-click"},
        "expect": 202,
    }
    first = await api.call(planner, "POST", "/api/v1/reports", **send)
    second = await api.call(planner, "POST", "/api/v1/reports", **send)
    assert second == {"document_id": first["document_id"], "status": "duplicate"}


async def test_equally_similar_names_come_in_the_order_people_read_them(api: Api) -> None:
    token = await api.token(Role.VIEWER, "Vera")
    page = await api.call(token, "GET", "/api/v1/graph/nodes", params={"q": "SHIP-50"})
    labels = [n["label"] for n in page["items"] if n["type"] == "SHIPMENT"]
    assert len(labels) > 3
    assert labels == sorted(labels)


async def test_the_graph_shows_facts_with_their_sources(api: Api) -> None:
    viewer = await api.token(Role.VIEWER, "Vera")
    found = await api.call(viewer, "GET", "/api/v1/graph/nodes", params={"q": "Port of Karachi"})
    assert found["certainty"] == "resolved"
    port = found["items"][0]
    around = await api.call(viewer, "GET", f"/api/v1/graph/nodes/{port['id']}")
    assert around["center"]["keys"] == ["erp:PORT-KHI"]
    assert {e["relation"] for e in around["edges"]} == {"PASSES_THROUGH"}
    assert all(e["evidence"] for e in around["edges"])

    before_import = await api.call(
        viewer, "GET", f"/api/v1/graph/nodes/{port['id']}",
        params={"known_at": "2020-01-01T00:00:00Z"},
    )  # fmt: skip
    assert before_import["edges"] == []

    suppliers = await api.call(
        viewer, "GET", "/api/v1/graph/nodes", params={"type": "SUPPLIER", "limit": 3}
    )
    assert len(suppliers["items"]) == 3
    rest = await api.call(
        viewer, "GET", "/api/v1/graph/nodes",
        params={"type": "SUPPLIER", "limit": 3, "after": suppliers["next_cursor"]},
    )  # fmt: skip
    assert len(rest["items"]) == 2
    assert rest["next_cursor"] is None

    ontology = await api.call(viewer, "GET", "/api/v1/ontology")
    assert "SHIPMENT" in {t["key"] for t in ontology["entity_types"]}


async def test_master_data_import_is_for_admins_and_strict(api: Api) -> None:
    planner = await api.token(Role.PLANNER, "Petra")
    admin = await api.token(Role.ADMIN, "Ada")
    data = {
        "source_system": "sap",
        "entities": [
            {"type": "SUPPLIER", "key": "V-77", "name": "Lahore Castings"},
            {"type": "PRODUCT", "key": "M-1", "name": "Bracket"},
            {"type": "NOT_A_TYPE", "key": "X", "name": "?"},
        ],
        "relations": [
            {"type": "SUPPLIES", "from": {"type": "SUPPLIER", "key": "V-77"},
             "to": {"type": "PRODUCT", "key": "M-1"}}
        ],
    }  # fmt: skip
    await api.call(planner, "POST", "/api/v1/master-data", json=data, expect=403)
    report = await api.call(admin, "POST", "/api/v1/master-data", json=data)
    assert report["created"] == 3
    assert report["rejected"] == 1
    assert "NOT_A_TYPE" in report["problems"][0]
    await api.call(admin, "POST", "/api/v1/master-data", json={"oops": 1}, expect=422)


async def test_policy_changes_are_versioned_and_checked(api: Api) -> None:
    admin = await api.token(Role.ADMIN, "Ada")
    changed = await api.call(admin, "PATCH", "/api/v1/policy", json={"dual_approval_above": "1000"})
    assert (changed["version"], changed["changed_by"]) == (1, "Ada")
    problem = await api.call(
        admin, "PATCH", "/api/v1/policy", json={"horizon_days": 9999}, expect=422
    )
    assert "horizon_days" in problem["detail"]
    assert (await api.call(admin, "GET", "/api/v1/policy"))["version"] == 1


async def test_nothing_without_a_token_and_nothing_of_another_tenant(api: Api) -> None:
    planner = await api.token(Role.PLANNER, "Petra")
    case = await reported(api, planner)
    evidence = case["evidence_ids"][0]
    assert (await api.call(planner, "GET", f"/api/v1/documents/{evidence}"))["channel"] == "manual"

    for path in ("cases", "me", "graph/nodes", "insights", "operations", "policy", "ontology"):
        await api.call(None, "GET", f"/api/v1/{path}", expect=401)
    await api.call("trc_guess", "GET", "/api/v1/cases", expect=401)

    other = await api.world.container.access.create_tenant("Other company")
    spy = await api.token(Role.ADMIN, "Spy", other.id)
    node = case["analysis"]["situation"]["named"][0]["id"]
    assert (await api.call(spy, "GET", "/api/v1/cases", params={"show": "all"}))["items"] == []
    for path in (f"cases/{case['id']}", f"documents/{evidence}", f"graph/nodes/{node}"):
        await api.call(spy, "GET", f"/api/v1/{path}", expect=404)
    await api.call(
        spy, "POST", f"/api/v1/cases/{case['id']}/approve", expect=404,
        json={"fingerprint": case["plan"]["fingerprint"]},
    )  # fmt: skip
    await api.call(spy, "POST", f"/api/v1/cases/{case['id']}/retry", expect=404)


async def test_operations_show_the_backlog(api: Api) -> None:
    planner = await api.token(Role.PLANNER, "Petra")
    await api.call(
        planner, "POST", "/api/v1/reports", expect=202, json=CONGESTION,
        headers={"Idempotency-Key": "not-processed-yet"},
    )  # fmt: skip
    before = await api.call(planner, "GET", "/api/v1/operations")
    assert before["outbox"]["pending"] >= 1
    await api.world.settle()
    after = await api.call(planner, "GET", "/api/v1/operations")
    assert after["outbox"] == {}
    assert after["runs"] == {"waiting": 1}
    assert after["reads_signals"] == "keywords"


async def test_the_example_in_the_integration_guide_is_accepted(api: Api) -> None:
    guide = Path("INTEGRATION.md").read_text(encoding="utf-8")  # noqa: ASYNC240
    example = json.loads(guide.split("```json\n")[1].split("```")[0])
    admin = await api.token(Role.ADMIN, "Ada")
    report = await api.call(admin, "POST", "/api/v1/master-data", json=example)
    assert report["problems"] == []
    assert report["created"] == len(example["entities"]) + len(example["relations"])


async def test_an_email_in_the_companys_own_words_finds_what_it_is_about(api: Api) -> None:
    planner = await api.token(Role.PLANNER, "Petra")
    await api.world.email("Update", "Congestion at the Port of\nKarachi. Port Qasim is open.")
    [case] = (await api.call(planner, "GET", "/api/v1/cases"))["items"]
    assert case["late_orders"] > 0


async def test_an_email_nobody_understood_waits_for_a_person(api: Api) -> None:
    planner = await api.token(Role.PLANNER, "Petra")
    viewer = await api.token(Role.VIEWER, "Vera")
    intake = api.world.container.email_intake
    for number, text in enumerate(["Crane 4 at Karachi broke down.", "Lunch on Friday?"]):
        raw = raw_email(subject=f"News {number}", body=text)
        await intake.receive(
            InboundEmail(api.world.tenant, "mail", f"odd-{number}", raw), MessageContext()
        )
    unread = {e["title"]: e for e in await api.call(viewer, "GET", "/api/v1/emails/unread")}
    assert "Crane 4" in unread["News 0"]["text"]

    lunch, crane = (f"/api/v1/emails/{unread[t]['id']}" for t in ("News 1", "News 0"))
    await api.call(viewer, "POST", f"{lunch}/set-aside", expect=403)
    assert (await api.call(planner, "POST", f"{lunch}/set-aside"))["status"] == "unrecognised"
    receipt = await api.call(planner, "POST", f"{crane}/report", json=CONGESTION)
    assert receipt["status"] == "accepted"
    again = await api.call(planner, "POST", f"{crane}/report", json=CONGESTION)
    assert again["status"] == "duplicate"
    assert await api.call(viewer, "GET", "/api/v1/emails/unread") == []

    await api.world.settle()  # exactly one case, and its evidence is the email itself
    [case] = (await api.call(planner, "GET", "/api/v1/cases"))["items"]
    detail = await api.call(planner, "GET", f"/api/v1/cases/{case['id']}")
    assert "Crane 4" in json.dumps(detail)
