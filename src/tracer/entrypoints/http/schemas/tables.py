"""A company's own tables: what is known, a file and how it is read, what an import does."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from tracer.entrypoints.http.schemas.master_data import ImportReportOut
from tracer.modules.knowledge.application.table_imports import Preview, TableStatus
from tracer.modules.knowledge.application.table_translation import Translation
from tracer.modules.knowledge.domain.tables.catalogue import Reads
from tracer.modules.knowledge.domain.tables.cells import text
from tracer.modules.knowledge.domain.tables.mapping import MAX_WORDS, TableMapping
from tracer.modules.knowledge.domain.tables.words import UNITS
from tracer.modules.orchestration.application.onboarding import Look

SOURCE_NAME = r"^[a-z0-9][a-z0-9_.-]{1,59}$"
MAX_FIELDS = 40
UNIT_CHOICES = {unit: unit.lower() for unit in UNITS}
EXAMPLES = 3
EXAMPLE_CHARACTERS = 60

type _Name = Annotated[str, StringConstraints(max_length=40)]
type _Text = Annotated[str, StringConstraints(max_length=120)]


class MappingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: dict[_Name, _Text] = Field(max_length=MAX_FIELDS)
    constants: dict[_Name, _Text] = Field(default={}, max_length=MAX_FIELDS)
    units: dict[_Text, _Name] = Field(default={}, max_length=MAX_WORDS)
    statuses: dict[_Text, _Name] = Field(default={}, max_length=MAX_WORDS)
    decimal: str | None = None
    dates: str | None = None
    repeats: bool = False
    complete: bool = True

    def to_mapping(self) -> TableMapping:
        return TableMapping(**self.model_dump())


class LookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_system: str = Field(pattern=SOURCE_NAME)
    table: str = Field(max_length=30)


class ImportIn(LookIn):
    mapping: MappingIn


class FieldOut(BaseModel):
    name: str
    label: str
    reads: str
    required: bool
    gives: str
    choices: dict[str, str] | None
    known: int | None  # how many entries have it; None: not counted


class SavedMappingOut(BaseModel):
    source_system: str
    version: int
    saved_at: datetime
    saved_by: str


class TableOut(BaseModel):
    key: str
    label: str
    gives: str
    needed: bool
    fields: list[FieldOut]
    known: int
    as_of: datetime | None
    mappings: list[SavedMappingOut]

    @classmethod
    def of(cls, status: TableStatus) -> "TableOut":
        table = status.table
        return cls(
            key=table.key,
            label=table.label,
            gives=table.gives,
            needed=table.needed,
            fields=[
                FieldOut(
                    name=f.name,
                    label=f.label,
                    reads=f.reads.value,
                    required=f.required,
                    gives=f.gives,
                    choices=UNIT_CHOICES
                    if f.reads is Reads.UNIT
                    else f.choices and dict(f.choices),
                    known=status.with_field.get(f.name),
                )
                for f in table.fields
            ],
            known=status.known,
            as_of=status.as_of,
            mappings=[
                SavedMappingOut.model_validate(m, from_attributes=True) for m in status.mappings
            ],
        )


class ColumnOut(BaseModel):
    name: str
    examples: list[str]


class LookOut(BaseModel):
    file_id: UUID
    lines: int
    columns: list[ColumnOut]
    table: str
    mapping: dict[str, Any]
    questions: list[str]

    @classmethod
    def of(cls, look: Look) -> "LookOut":
        def examples(at: int) -> list[str]:
            found: list[str] = []
            for line in look.file.lines[:200]:
                value = text(line[at])[:EXAMPLE_CHARACTERS] if at < len(line) else ""
                if value and value not in found:
                    found.append(value)
                if len(found) == EXAMPLES:
                    break
            return found

        return cls(
            file_id=look.file_id,
            lines=len(look.file.lines),
            columns=[
                ColumnOut(name=name, examples=examples(i))
                for i, name in enumerate(look.file.columns)
            ],
            table=look.proposal.table,
            mapping=look.proposal.mapping.to_json(),
            questions=list(look.proposal.questions),
        )


class ProblemOut(BaseModel):
    line: int
    text: str
    left_out: bool


class ReadOut(BaseModel):
    """How the lines were understood."""

    lines: int
    used: int
    problem_count: int
    problems: list[ProblemOut]
    unknown_words: dict[str, list[str]]
    sample: list[dict[str, str]]

    @classmethod
    def of(cls, found: Translation) -> "ReadOut":
        return cls.model_validate(found, from_attributes=True)


class PreviewOut(BaseModel):
    read: ReadOut
    new: dict[str, int]
    unnamed: dict[str, list[str]]  # codes that no list of names has mentioned yet
    ends: int
    of: int

    @classmethod
    def of_preview(cls, preview: Preview) -> "PreviewOut":
        return cls(
            read=ReadOut.of(preview.translation),
            new=dict(preview.new),
            unnamed={kind: list(codes[:20]) for kind, codes in preview.unnamed.items()},
            ends=preview.ends,
            of=preview.of,
        )


class TableImportOut(BaseModel):
    read: ReadOut
    report: ImportReportOut


class ConnectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)


class ConnectionOut(BaseModel):
    id: UUID
    name: str
    expires_at: datetime


class NewConnectionOut(BaseModel):
    token: str  # shown once
