"""Which entity does this mention mean? ("SUP-001", "PO-1001", "Acme Componnents")

From certain to uncertain, stopping at the first answer that is unambiguous:

    1. the key is an identifier in the system that sent it          -> RESOLVED
    2. the key is an identifier in exactly one other system's data  -> RESOLVED
    3. exactly one entity carries this exact name (normalised)      -> RESOLVED
    4. names that resemble it                                       -> AMBIGUOUS, for a person
    5. nothing                                                      -> UNKNOWN

Similarity alone never resolves anything: it only proposes. Resolution never merges nodes.

``named_in`` asks the opposite question: which of the things this company knows does a text name?
Every company writes its codes differently, so its own master data decides what is a code or a
name, not a pattern: exact matches only, the longest one where several overlap, and nothing where
two things share the name.
"""

import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from tracer.modules.knowledge.application.canonical import canonical_ids
from tracer.modules.knowledge.application.graph_ports import GraphUnitOfWork, TenantOntologies
from tracer.modules.knowledge.domain.identity import GraphNodeId, normalize_alias
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.shared.errors import NotFoundError
from tracer.shared.identifiers import TenantId

MAX_CANDIDATES: Final = 5
MAX_NAMESAKES: Final = 100
MAX_WORDS_READ: Final = 3000
MAX_WORDS_IN_A_NAME: Final = 6
_WORD: Final = re.compile(r"[^\s,;:!?()\[\]\"'<>]+")  # a code may contain . - _ / and #
_SENTENCE_END: Final = re.compile(r"[.!?;](?=\s|$)|\n\s*\n")


class Certainty(StrEnum):
    RESOLVED = "resolved"
    AMBIGUOUS = "ambiguous"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Mention:
    text: str
    type_key: str | None  # subtypes match too: "FACILITY" finds a warehouse; None: any type
    source_system: str | None = None


@dataclass(frozen=True, slots=True)
class Resolution:
    mention: Mention
    certainty: Certainty
    how: str
    candidates: tuple[GraphNode, ...]  # one when resolved, most similar first otherwise

    @property
    def node(self) -> GraphNode | None:
        return self.candidates[0] if self.certainty is Certainty.RESOLVED else None


class EntityResolver:
    def __init__(
        self, unit_of_work: Callable[[], GraphUnitOfWork], ontologies: TenantOntologies
    ) -> None:
        self._unit_of_work = unit_of_work
        self._ontologies = ontologies

    async def resolve(self, tenant_id: TenantId, mention: Mention) -> Resolution:
        ontology = await self._ontologies.resolve_for_tenant(tenant_id)
        wanted = mention.type_key
        types = {k for k in ontology.entity_type_keys if wanted is None or ontology.is_a(k, wanted)}
        async with self._unit_of_work() as uow:
            keyed = await uow.nodes.nodes_for_key(tenant_id, mention.text, types)
            own = [i for system, i in keyed if system == mention.source_system]
            found = await self._load(uow, tenant_id, own or [i for _, i in keyed], types)
            if found:
                return _exact(mention, "identifier", found)

            normalized = normalize_alias(mention.text)
            if not normalized:
                return Resolution(mention, Certainty.UNKNOWN, "no match", ())
            named = await uow.nodes.nodes_for_alias(
                tenant_id, normalized, after=None, limit=MAX_NAMESAKES
            )
            found = await self._load(uow, tenant_id, named, types)
            if len(named) < MAX_NAMESAKES and found:  # a truncated list proves nothing
                return _exact(mention, "name", found)

            similar = await uow.nodes.similar_names(
                tenant_id, normalized, types, limit=MAX_CANDIDATES
            )
            found = await self._load(uow, tenant_id, [i for i, _ in similar], types)
        if found:
            return Resolution(mention, Certainty.AMBIGUOUS, "similar name", found)
        return Resolution(mention, Certainty.UNKNOWN, "no match", ())

    async def named_in(
        self, tenant_id: TenantId, text: str, types: Sequence[str]
    ) -> list[tuple[str, str, str]]:
        """The things of these types the text names, in its order: (type, as written, key)."""
        try:
            ontology = await self._ontologies.resolve_for_tenant(tenant_id)
        except NotFoundError:  # before the first import nothing is known, which is no error
            return []
        phrases = _phrases(text)
        async with self._unit_of_work() as uow:
            rows = await uow.nodes.nodes_called(
                tenant_id,
                {k for p in phrases for k in p.keys},
                {p.name for p in phrases if p.name},
            )
            canonical = await canonical_ids(uow.nodes, tenant_id, {row[2] for row in rows})
        called: dict[str, dict[GraphNodeId, tuple[str, str]]] = {}
        for match, type_key, node, code in rows:
            wanted = next((t for t in types if ontology.is_a(type_key, t)), None)
            if wanted:
                called.setdefault(match, {}).setdefault(canonical[node], (wanted, code))
        found, read_to = [], 0
        for phrase in phrases:  # by position, longest first
            if phrase.start < read_to:
                continue
            for match in (*phrase.keys, phrase.name):
                if len(things := called.get(match, {})) == 1:  # two things: a person must say
                    [(wanted, code)] = things.values()
                    found.append((wanted, phrase.text, code))
                    read_to = phrase.end
                    break
        return found

    async def _load(
        self,
        uow: GraphUnitOfWork,
        tenant_id: TenantId,
        node_ids: list[GraphNodeId],
        types: Collection[str],
    ) -> tuple[GraphNode, ...]:
        """The canonical nodes, once each, in the given order."""
        canonical = await canonical_ids(uow.nodes, tenant_id, node_ids)
        nodes = await uow.nodes.get_many(tenant_id, set(canonical.values()))
        ordered = dict.fromkeys(canonical[i] for i in node_ids)
        return tuple(nodes[i] for i in ordered if nodes[i].type_key in types)


@dataclass(frozen=True, slots=True)
class _Phrase:
    start: int  # its first word
    end: int  # one past its last word
    text: str
    keys: tuple[str, ...]  # what it would be as a code
    name: str  # what it would be as a name, "" if it cannot be one


def _phrases(text: str) -> list[_Phrase]:
    phrases: list[_Phrase] = []
    first = 0
    for sentence in _SENTENCE_END.split(text):
        words = _WORD.findall(sentence)[: MAX_WORDS_READ - first]
        for i, word in enumerate(words):
            for length in range(min(MAX_WORDS_IN_A_NAME, len(words) - i), 0, -1):
                written = " ".join(words[i : i + length])
                code = length == 1 and _may_be_code(word)
                keys = tuple(dict.fromkeys((word, word.upper()))) if code else ()
                # One ordinary word in lower case is a word, even if something is called that.
                name = normalize_alias(written) if length > 1 or word != word.lower() else ""
                if keys or name:
                    phrases.append(_Phrase(first + i, first + i + length, written, keys, name))
        first += len(words)
    return phrases


def _may_be_code(word: str) -> bool:
    if word.isdigit():
        return len(word) > 4  # "14 days" and "2026" are not codes
    return len(word) > 2 and (word.isupper() or any(c.isdigit() for c in word))


def _exact(mention: Mention, how: str, found: tuple[GraphNode, ...]) -> Resolution:
    if len(found) == 1:
        return Resolution(mention, Certainty.RESOLVED, how, found)
    return Resolution(mention, Certainty.AMBIGUOUS, f"shared {how}", found[:MAX_CANDIDATES])
