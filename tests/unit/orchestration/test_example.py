"""The example everybody sees first must be true: its answers come from the planner, for every
question a visitor can ask, and its email really says what the page claims was read from it."""

from datetime import timedelta
from itertools import product
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.support import T0, make_settings
from tracer.bootstrap.composition_root import build_container
from tracer.entrypoints.http.app import create_app
from tracer.modules.ingestion.adapters.email.keyword_extractor import KeywordDisruptionExtractor
from tracer.modules.ingestion.domain.email import ParsedEmail
from tracer.modules.orchestration.application.example import Question, email


@pytest.fixture(scope="module")
def client() -> Any:
    with TestClient(create_app(build_container(make_settings()))) as client:
        yield client


def ask(client: TestClient, **question: Any) -> Any:
    response = client.get("/api/v1/example", params=question)
    assert response.status_code == 200
    return response.json()


def late(outcome: Any) -> dict[str, int]:
    return {o["label"]: o["late_days"] for o in outcome["orders"] if o["late_days"]}


def cost(option: Any) -> float:
    return float(option["expected_total"]["amount"])


def test_it_is_open_and_says_who_waits_and_what_helps(client: TestClient) -> None:
    told = ask(client)
    assert late(told["impact"]) == {"SO-311": 6, "SO-314": 4}
    best, *others = told["options"]["items"]
    assert best["recommended"]
    assert late(best["likely"]) == {"SO-314": 4}  # the cheaper of the two waits
    assert [a["description"] for a in best["actions"]][:3] == [
        # What is certainly there goes to the urgent order.
        "Transfer 60 x ball bearing 6204 from Bremen to Hamburg for SO-311",
        "Reserve 60 x ball bearing 6204 in stock in Bremen for SO-320",
        "Buy 50 x ball bearing 6204 from Delta Bearings for Bremen",
    ]
    # Everybody in time costs more than one late customer: both are shown.
    assert [o["strategy"] for o in others] == ["cautious", "do_nothing"]
    assert late(others[0]["likely"]) == {}


def test_what_the_visitor_changes_changes_the_plan(client: TestClient) -> None:
    def actions(**question: Any) -> str:
        return " ".join(
            a["description"] for a in ask(client, **question)["options"]["items"][0]["actions"]
        )

    assert "Expedite PO-1048" in actions(other_supplier=False)
    assert "Bremen to Hamburg" not in actions(transfers=False)
    assert actions(delay_days=14).count("late") == 0  # two weeks: nobody is left to wait
    assert ask(client, max_spend=0)["options"]["items"][0]["strategy"] == "do_nothing"


def test_every_question_has_an_answer_that_keeps_its_limits(client: TestClient) -> None:
    questions = product((2, 7, 14), (0, 60, 200), (None, 0, 500), (True, False), (True, False))
    names = ("delay_days", "in_stock", "max_spend", "transfers", "other_supplier")
    for values in questions:
        asked = {n: v for n, v in zip(names, values, strict=True) if v is not None}
        items = ask(client, **asked)["options"]["items"]
        nothing = next(o for o in items if o["strategy"] == "do_nothing")
        assert items[0]["recommended"]
        assert all(float(o["spend"]["amount"]) <= asked.get("max_spend", 1e9) for o in items)
        assert cost(items[0]) <= cost(nothing)


@pytest.mark.parametrize("question", [{"delay_days": 15}, {"max_spend": 123}, {"tenant": "x"}])
def test_only_the_offered_choices_can_be_asked(client: TestClient, question: Any) -> None:
    assert client.get("/api/v1/example", params=question).status_code == 422


@pytest.mark.parametrize("days", [2, 7, 14])
def test_the_email_says_what_the_page_claims_was_read(days: int) -> None:
    text = email(Question(delay_days=days), T0)
    read = KeywordDisruptionExtractor().extract(
        ParsedEmail(
            message_id=None, sender=None, subject="PO-1048", sent_at=T0, body_text=text,
            attachment_names=(),
        ),
        [("SHIPMENT", "PO-1048", "PO-1048")],
    )  # fmt: skip
    assert read is not None
    assert (read.kind, read.impact_end) == ("shipment_delay", T0 + timedelta(days=days))
    assert "PO-1048" in str(read.references)
