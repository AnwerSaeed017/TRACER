"""Structured answers from a language model, with limits.

One adapter covers every provider that speaks the OpenAI chat-completions format (Groq, Gemini,
Ollama, OpenAI, a company's own endpoint): a provider is an address, a key and a model name.

    budget left today?  no -> ModelUnavailableError (callers have a deterministic fallback)
    ask                 timeout, 429 and 5xx: the next try, then the next provider
    validate            against the Pydantic schema; one re-ask that quotes the error
    record              every call: task, prompt version, tokens, time, outcome. Never the text.

The model is given no tools and its answer is only ever data.
"""

import asyncio
import logging
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from time import monotonic
from typing import Any, Final, Protocol
from uuid import UUID

import httpx2
from pydantic import BaseModel, ValidationError

from tracer.shared.clock import Clock

logger = logging.getLogger("tracer.models")

TRIES_PER_PROVIDER: Final = 2
MAX_RETRY_WAIT_SECONDS: Final = 10.0
# Which case a call belongs to, for the record. Set by the workflow runner.
model_subject: ContextVar[tuple[UUID, UUID] | None] = ContextVar("model_subject", default=None)


class ModelUnavailableError(Exception):
    """No usable answer: use the deterministic way."""


@dataclass(frozen=True, slots=True)
class ModelProvider:
    name: str
    base_url: str
    model: str
    api_key: str

    def __repr__(self) -> str:  # never print the key
        return f"ModelProvider({self.name}, {self.model})"


@dataclass(frozen=True, slots=True, kw_only=True)
class Prompt:
    task: str
    version: int
    system: str
    user: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelCall:
    at: datetime
    tenant_id: UUID | None
    case_id: UUID | None
    task: str
    prompt_version: int
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    milliseconds: int
    outcome: str  # "ok" | "invalid" | "http_429" | "timeout" ...


class ModelCallLog(Protocol):
    async def record(self, call: ModelCall) -> None: ...

    async def tokens_since(self, moment: datetime) -> int: ...


class ModelGateway:
    def __init__(
        self,
        client: httpx2.AsyncClient,
        providers: Sequence[ModelProvider],
        log: ModelCallLog,
        clock: Clock,
        *,
        daily_token_budget: int,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._providers = tuple(providers)
        self._log = log
        self._clock = clock
        self._budget = daily_token_budget
        self._sleep = sleep

    async def ask[T: BaseModel](self, prompt: Prompt, schema: type[T], *, max_tokens: int) -> T:
        midnight = self._clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
        if await self._log.tokens_since(midnight) >= self._budget:
            raise ModelUnavailableError("the daily token budget is used up")
        for provider in self._providers:
            messages = [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.user},
            ]
            for attempt in range(1, TRIES_PER_PROVIDER + 1):
                text, wait = await self._call(provider, prompt, schema, messages, max_tokens)
                if text is not None:
                    try:
                        return schema.model_validate_json(text)
                    except ValidationError as error:
                        problems = "; ".join(
                            f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()
                        )
                        messages += [
                            {"role": "assistant", "content": text},
                            {"role": "user", "content": f"That is not valid: {problems[:500]}. "
                                                        "Answer again with valid JSON only."},
                        ]  # fmt: skip
                elif wait is None:
                    break  # this provider will not answer; try the next one
                elif attempt < TRIES_PER_PROVIDER:
                    await self._sleep(wait)
        raise ModelUnavailableError("no provider gave a usable answer")

    async def _call(
        self,
        provider: ModelProvider,
        prompt: Prompt,
        schema: type[BaseModel],
        messages: list[dict[str, str]],
        max_tokens: int,
    ) -> tuple[str | None, float | None]:
        """The answer's text; or None and how long to wait before trying again (None: do not)."""
        started = monotonic()
        text: str | None = None
        wait: float | None = None
        usage: dict[str, Any] = {}
        try:
            response = await self._client.post(
                f"{provider.base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {provider.api_key}"},
                json={
                    "model": provider.model,
                    "messages": messages,
                    "temperature": 0,
                    "max_tokens": max_tokens,
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {"name": prompt.task, "schema": schema.model_json_schema()},
                    },
                },
            )
        except httpx2.TimeoutException:
            outcome, wait = "timeout", 0.5
        except httpx2.HTTPError as error:
            outcome, wait = type(error).__name__.lower(), 0.5
        else:
            status = response.status_code
            if response.is_success:
                try:
                    body = response.json()
                    text = str(body["choices"][0]["message"]["content"] or "")
                    usage, outcome = body.get("usage") or {}, "ok"
                except (ValueError, KeyError, IndexError, TypeError):
                    outcome = "malformed"
            else:
                outcome = f"http_{status}"
                if status == HTTPStatus.TOO_MANY_REQUESTS or response.is_server_error:
                    wait = _retry_after(response)
        tenant, case = model_subject.get() or (None, None)
        await self._log.record(
            ModelCall(
                at=self._clock.now(),
                tenant_id=tenant,
                case_id=case,
                task=prompt.task,
                prompt_version=prompt.version,
                provider=provider.name,
                model=provider.model,
                tokens_in=int(usage.get("prompt_tokens") or 0),
                tokens_out=int(usage.get("completion_tokens") or 0),
                milliseconds=round((monotonic() - started) * 1000),
                outcome=outcome,
            )
        )
        if outcome != "ok":
            logger.warning(
                "model call failed",
                extra={"provider": provider.name, "task": prompt.task, "outcome": outcome},
            )
        return text, wait


def _retry_after(response: httpx2.Response) -> float | None:
    """How long the provider asks to wait; None if that is longer than a case should."""
    try:
        seconds = float(response.headers.get("retry-after", "1"))
    except ValueError:
        seconds = 1.0
    return seconds if seconds <= MAX_RETRY_WAIT_SECONDS else None
