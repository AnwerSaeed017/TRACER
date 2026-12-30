"""The gateway against scripted HTTP answers: retries, fallback, re-asking, budget, records."""

import json
from collections.abc import Callable
from datetime import datetime
from uuid import uuid4

import httpx2
import pytest
from pydantic import BaseModel

from tests.support import T0
from tracer.platform.model_gateway.gateway import (
    ModelCall,
    ModelGateway,
    ModelProvider,
    ModelUnavailableError,
    Prompt,
    model_subject,
)
from tracer.shared.clock import FrozenClock

PROMPT = Prompt(task="test", version=3, system="be brief", user="hello")
FIRST = ModelProvider("first", "http://first/v1", "model-a", "key-a")
SECOND = ModelProvider("second", "http://second/v1", "model-b", "key-b")


class Answer(BaseModel):
    number: int


class Log:
    def __init__(self, used: int = 0) -> None:
        self.calls: list[ModelCall] = []
        self._used = used

    async def record(self, call: ModelCall) -> None:
        self.calls.append(call)

    async def tokens_since(self, moment: datetime) -> int:
        return self._used


def says(text: str) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )


class Script:
    """Answers in order; remembers what was asked and how long the gateway waited."""

    def __init__(self, *answers: httpx2.Response | Exception) -> None:
        self._answers = list(answers)
        self.requests: list[httpx2.Request] = []
        self.waits: list[float] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)


def gateway(
    script: Script, log: Log, *providers: ModelProvider, budget: int = 1000
) -> ModelGateway:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(script))
    return ModelGateway(
        client,
        providers or (FIRST,),
        log,
        FrozenClock(T0),
        daily_token_budget=budget,
        sleep=script.sleep,
    )


async def test_an_answer_is_validated_and_recorded_without_its_text() -> None:
    script, log = Script(says('{"number": 7}')), Log()
    tenant, case = uuid4(), uuid4()
    token = model_subject.set((tenant, case))
    try:
        answer = await gateway(script, log).ask(PROMPT, Answer, max_tokens=50)
    finally:
        model_subject.reset(token)
    assert answer.number == 7
    [call] = log.calls
    assert (call.tenant_id, call.case_id, call.prompt_version) == (tenant, case, 3)
    assert (call.tokens_in, call.tokens_out, call.outcome) == (10, 5, "ok")
    assert "hello" not in repr(call)
    sent = json.loads(script.requests[0].content)
    assert sent["temperature"] == 0
    assert sent["response_format"]["json_schema"]["schema"]["required"] == ["number"]


async def test_an_invalid_answer_is_asked_again_once_with_the_reason() -> None:
    script = Script(says('{"number": "many"}'), says('{"number": 2}'))
    assert (await gateway(script, Log()).ask(PROMPT, Answer, max_tokens=50)).number == 2
    messages = json.loads(script.requests[1].content)["messages"]
    assert messages[-2] == {"role": "assistant", "content": '{"number": "many"}'}
    assert "number" in messages[-1]["content"]


@pytest.mark.parametrize(
    ("failure", "waited"),
    [
        (lambda: httpx2.Response(429, headers={"retry-after": "3"}), [3.0]),
        (lambda: httpx2.Response(503), None),
        (lambda: httpx2.ReadTimeout("slow"), [0.5]),
    ],
)
async def test_a_passing_problem_is_tried_again(
    failure: Callable[[], httpx2.Response | Exception], waited: list[float] | None
) -> None:
    script = Script(failure(), says('{"number": 1}'))
    assert (await gateway(script, Log()).ask(PROMPT, Answer, max_tokens=50)).number == 1
    assert len(script.waits) == 1
    if waited is not None:
        assert script.waits == waited


async def test_the_next_provider_answers_when_the_first_refuses_or_asks_for_too_long_a_wait() -> (
    None
):
    for refusal in (
        httpx2.Response(401),
        httpx2.Response(429, headers={"retry-after": "3600"}),
    ):
        script, log = Script(refusal, says('{"number": 4}')), Log()
        answer = await gateway(script, log, FIRST, SECOND).ask(PROMPT, Answer, max_tokens=50)
        assert answer.number == 4
        assert [c.provider for c in log.calls] == ["first", "second"]
        assert script.waits == []


async def test_no_usable_answer_anywhere() -> None:
    script = Script(says("no json"), says("still none"))
    with pytest.raises(ModelUnavailableError):
        await gateway(script, Log()).ask(PROMPT, Answer, max_tokens=50)


async def test_nothing_is_sent_once_the_daily_budget_is_used() -> None:
    script = Script()
    with pytest.raises(ModelUnavailableError, match="budget"):
        await gateway(script, Log(used=1000)).ask(PROMPT, Answer, max_tokens=50)
    assert script.requests == []


def test_a_provider_never_prints_its_key() -> None:
    assert "key-a" not in repr(FIRST)
