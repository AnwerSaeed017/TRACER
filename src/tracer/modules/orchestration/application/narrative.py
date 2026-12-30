"""The explanation a person reads before deciding.

A template can always write it from computed facts. A model may write it better, but its text is
shown only if it passes two checks in code: every citation exists, and every number in it occurs
in the facts it was given. Otherwise the template's text is used, and the case says so.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from tracer.modules.retrieval.domain.context import CompiledContext

_NUMBER: Final = re.compile(r"\d[\d,]*(?:\.\d+)?")
_CITATION: Final = re.compile(r"\[[FP]\d+\]")
# Written-out numbers are numbers too. Not "one": it is mostly a pronoun.
_SPELLED: Final = {
    "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
    "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
    "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18", "nineteen": "19",
    "twenty": "20",
}  # fmt: skip
_WORD: Final = re.compile(rf"\b(?:{'|'.join(_SPELLED)})\b", re.IGNORECASE)
MAX_WORDS: Final = 220


class ExplanationWriter(Protocol):
    async def write(self, context: CompiledContext) -> str: ...


@dataclass(frozen=True, slots=True)
class Explanation:
    text: str
    written_by: str  # "model" | "template"
    rejected_because: str | None = None  # why the model's text was not used


def problems_with(answer: str, context: CompiledContext) -> tuple[str, ...]:
    """Why this text must not be shown; empty means it may."""
    problems = []
    cited = set(_CITATION.findall(answer))
    unknown = sorted(c for c in cited if c.strip("[]") not in context.sources)
    if unknown:
        problems.append(f"cites sources that do not exist: {', '.join(unknown)}")
    if not cited - set(unknown):
        problems.append("cites nothing")
    allowed = _numbers(_CITATION.sub(" ", context.text))
    invented = sorted(_numbers(_CITATION.sub(" ", answer)) - allowed)
    if invented:
        problems.append(f"states numbers that are not in the facts: {', '.join(invented)}")
    if len(answer.split()) > MAX_WORDS:
        problems.append("is too long")
    return tuple(problems)


def _numbers(text: str) -> set[str]:
    found = set()
    for raw in _NUMBER.findall(text):
        number = raw.replace(",", "").rstrip(".")
        whole, _, fraction = number.partition(".")
        fraction = fraction.rstrip("0")
        found.add(f"{int(whole)}.{fraction}" if fraction else str(int(whole)))
    return found | {_SPELLED[w.lower()] for w in _WORD.findall(text)}


async def explain(
    writer: ExplanationWriter | None, context: CompiledContext | None, template: Sequence[str]
) -> Explanation:
    fallback = " ".join(template)
    if writer is None or context is None:
        return Explanation(fallback, "template")
    try:
        text = (await writer.write(context)).strip()
    except Exception as error:  # an explanation is never worth failing a case
        return Explanation(fallback, "template", f"the model failed ({type(error).__name__})")
    problems = problems_with(text, context)
    if problems:
        return Explanation(fallback, "template", "the model's text " + "; ".join(problems))
    return Explanation(text, "model")
