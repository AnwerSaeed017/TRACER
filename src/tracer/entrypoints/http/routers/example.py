"""The worked example behind the introduction. Open to everybody: it shows an invented company."""

from enum import IntEnum
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from tracer.entrypoints.http.dependencies import ContainerDep
from tracer.modules.orchestration.application.example import Question

router = APIRouter(prefix="/api/v1", tags=["example"])


# A few choices instead of any number: every answer can be kept, so nobody can make this expensive.
class Delay(IntEnum):
    SHORT = 2
    WEEK = 7
    LONG = 14


class InStock(IntEnum):
    NONE = 0
    SOME = 60
    MORE = 200


class Spend(IntEnum):
    NOTHING = 0
    LITTLE = 500


class QuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    delay_days: Delay = Delay.WEEK
    in_stock: InStock = InStock.SOME
    max_spend: Spend | None = None
    transfers: bool = True
    other_supplier: bool = True


@router.get("/example", summary="What TRACER says about one late delivery of an invented company")
def example(asked: Annotated[QuestionIn, Query()], container: ContainerDep) -> dict[str, Any]:
    return container.example.answer(Question(**asked.model_dump()))
