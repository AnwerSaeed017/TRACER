"""The two jobs a model does: read signals from text, and write the explanation."""

from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from tracer.modules.orchestration.adapters.models import prompts
from tracer.modules.reasoning.domain.abduction import Observation
from tracer.modules.reasoning.domain.causes import SIGNALS
from tracer.modules.retrieval.domain.context import CompiledContext
from tracer.modules.retrieval.domain.passages import Passage
from tracer.platform.model_gateway.gateway import ModelGateway, Prompt

CONFIDENCE: Final = 0.9  # a quoted reading; the model is not asked how sure it feels
_KEYS: Final = {s.key for s in SIGNALS if not s.structural}
_LISTED: Final = "\n".join(f"- {s.key}: {s.question}" for s in SIGNALS if not s.structural)


class _Signal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    passage: int = Field(description="the passage number")
    signal: str = Field(description="a key from the list")
    present: bool
    quote: str = Field(description="copied exactly from the passage")


class _Signals(BaseModel):
    model_config = ConfigDict(extra="forbid")
    signals: list[_Signal]


class _Explanation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


class ModelSignalReader:
    def __init__(self, gateway: ModelGateway) -> None:
        self._gateway = gateway

    async def read(self, passages: Sequence[Passage]) -> tuple[Observation, ...]:
        shown = "\n".join(
            f"[{i}] <evidence>{_defused(p.text)}</evidence>" for i, p in enumerate(passages, 1)
        )
        answer = await self._gateway.ask(
            Prompt(
                task="read_signals",
                version=prompts.SIGNALS_VERSION,
                system=prompts.SIGNALS_SYSTEM,
                user=prompts.SIGNALS_USER.format(signals=_LISTED, passages=shown),
            ),
            _Signals,
            max_tokens=1500,
        )
        found = []
        for item in answer.signals:
            if item.signal not in _KEYS or not 1 <= item.passage <= len(passages):
                continue
            passage = passages[item.passage - 1]
            if not _quoted(item.quote, passage.text):
                continue  # words nobody wrote are not evidence
            found.append(
                Observation(
                    signal=item.signal,
                    present=item.present,
                    confidence=CONFIDENCE,
                    evidence_id=str(passage.document_id),
                    quote=item.quote.strip(),
                )
            )
        return tuple(found)


class ModelExplanationWriter:
    def __init__(self, gateway: ModelGateway) -> None:
        self._gateway = gateway

    async def write(self, context: CompiledContext) -> str:
        answer = await self._gateway.ask(
            Prompt(
                task="explain_case",
                version=prompts.EXPLAIN_VERSION,
                system=prompts.EXPLAIN_SYSTEM,
                user=prompts.EXPLAIN_USER.format(context=context.text),
            ),
            _Explanation,
            max_tokens=2000,
        )
        return answer.text


def _defused(text: str) -> str:
    return text.replace("<", "(").replace(">", ")")


def _quoted(quote: str, text: str) -> bool:
    wanted = " ".join(quote.split()).casefold()
    return len(wanted) >= 3 and wanted in " ".join(_defused(text).split()).casefold()
