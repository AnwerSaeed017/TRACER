"""The jobs a model does: read signals from text, write the explanation, and say what the columns
of a table are called in a language the word lists do not know."""

from collections.abc import Mapping, Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from tracer.modules.knowledge.domain.tables.catalogue import TABLES, Table
from tracer.modules.knowledge.domain.tables.mapping import Suggestion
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


class _Column(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: int = Field(description="the column's number")
    field: str = Field(description="a field name from the chosen table")


class _Columns(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table: str = Field(description="a table key from the list")
    columns: list[_Column]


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


class ModelColumnReader:
    """Sees the names of columns and what kind of values they hold, never a value."""

    def __init__(self, gateway: ModelGateway) -> None:
        self._gateway = gateway

    async def suggest(self, columns: Mapping[str, str], table: str | None) -> Suggestion | None:
        shown = "\n".join(
            f"{i}. <evidence>{_defused(name)}</evidence> ({kind})"
            for i, (name, kind) in enumerate(columns.items(), 1)
        )
        tables = [TABLES[table]] if table else TABLES.values()
        answer = await self._gateway.ask(
            Prompt(
                task="read_columns",
                version=prompts.COLUMNS_VERSION,
                system=prompts.COLUMNS_SYSTEM,
                user=prompts.COLUMNS_USER.format(
                    tables="\n\n".join(_described(t) for t in tables), columns=shown
                ),
            ),
            _Columns,
            max_tokens=1500,
        )
        names = list(columns)
        if (chosen := TABLES.get(answer.table)) is None:
            return None
        return Suggestion(
            chosen.key,
            {
                c.field: names[c.column - 1]
                for c in answer.columns
                if chosen.field(c.field) and 1 <= c.column <= len(names)
            },
        )


def _described(table: Table) -> str:
    fields = "\n".join(f"- {f.name}: {f.label}" for f in table.fields)
    return f"Table {table.key} ({table.label}):\n{fields}"


def _defused(text: str) -> str:
    return text.replace("<", "(").replace(">", ")")


def _quoted(quote: str, text: str) -> bool:
    wanted = " ".join(quote.split()).casefold()
    return len(wanted) >= 3 and wanted in " ".join(_defused(text).split()).casefold()
