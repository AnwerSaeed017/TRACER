"""Bringing a company's own tables in: by hand the first time, by a nightly job afterwards."""

from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request

from tracer.entrypoints.http.body import read_limited_body
from tracer.entrypoints.http.dependencies import ContainerDep, PrincipalDep
from tracer.entrypoints.http.schemas.master_data import ImportReportOut
from tracer.entrypoints.http.schemas.tables import (
    SOURCE_NAME,
    ConnectionIn,
    ConnectionOut,
    ImportIn,
    LookIn,
    LookOut,
    NewConnectionOut,
    PreviewOut,
    ReadOut,
    TableImportOut,
    TableOut,
)
from tracer.modules.governance.domain.access import Role
from tracer.modules.knowledge.application.master_data import ImportReport
from tracer.modules.knowledge.application.table_translation import Translation

router = APIRouter(prefix="/api/v1", tags=["tables"])

MAX_FILE_BYTES = 20 * 1024 * 1024


@router.get("/tables", summary="The tables that can be used, and what is known of each")
async def tables(container: ContainerDep, by: PrincipalDep) -> list[TableOut]:
    return [TableOut.of(s) for s in await container.onboarding.status(by.tenant_id)]


@router.post("/tables/files", summary="Look at a file: which table it is, which column is what")
async def look(
    request: Request,
    container: ContainerDep,
    by: PrincipalDep,
    source: Annotated[str, Query(pattern=SOURCE_NAME)],
    table: Annotated[str | None, Query(max_length=30)] = None,
) -> LookOut:
    by.require(Role.ADMIN)
    content = await read_limited_body(request, MAX_FILE_BYTES)
    return LookOut.of(
        await container.onboarding.look(by, content, source_system=source, table=table)
    )


@router.post("/tables/files/{file_id}/look", summary="Look at it as another table")
async def look_again(
    file_id: UUID, body: LookIn, container: ContainerDep, by: PrincipalDep
) -> LookOut:
    return LookOut.of(
        await container.onboarding.look_again(
            by, file_id, source_system=body.source_system, table=body.table
        )
    )


@router.post("/tables/files/{file_id}/preview", summary="What importing it would do")
async def preview(
    file_id: UUID, body: ImportIn, container: ContainerDep, by: PrincipalDep
) -> PreviewOut:
    found = await container.onboarding.preview(
        by,
        file_id,
        source_system=body.source_system,
        table=body.table,
        mapping=body.mapping.to_mapping(),
    )
    return PreviewOut.of_preview(found)


@router.post("/tables/files/{file_id}/import", summary="Import it and keep the mapping")
async def run(
    file_id: UUID, body: ImportIn, container: ContainerDep, by: PrincipalDep
) -> TableImportOut:
    return _imported(
        *await container.onboarding.run(
            by,
            file_id,
            source_system=body.source_system,
            table=body.table,
            mapping=body.mapping.to_mapping(),
        )
    )


@router.put("/tables/{source}/{table}", summary="The current file of a table mapped before")
async def receive(
    request: Request,
    container: ContainerDep,
    by: PrincipalDep,
    source: Annotated[str, Path(pattern=SOURCE_NAME)],
    table: Annotated[str, Path(max_length=30)],
    ends_most: bool = False,
) -> TableImportOut:
    """For a nightly job. ``ends_most``: it is right that most known entries are not in it."""
    by.require(Role.CONNECTOR)
    content = await read_limited_body(request, MAX_FILE_BYTES)
    return _imported(
        *await container.onboarding.receive(
            by, content, source_system=source, table=table, ends_most=ends_most
        )
    )


@router.get("/connections", summary="The programs that may bring data in")
async def connections(container: ContainerDep, by: PrincipalDep) -> list[ConnectionOut]:
    return [
        ConnectionOut(id=t.id, name=t.principal.name, expires_at=t.expires_at)
        for t in await container.access.connections(by)
    ]


@router.post("/connections", status_code=HTTPStatus.CREATED, summary="A token for a program")
async def connect(
    body: ConnectionIn, container: ContainerDep, by: PrincipalDep
) -> NewConnectionOut:
    return NewConnectionOut(token=await container.access.connect(by, body.name))


@router.delete(
    "/connections/{token_id}", status_code=HTTPStatus.NO_CONTENT, summary="End its access"
)
async def disconnect(token_id: UUID, container: ContainerDep, by: PrincipalDep) -> None:
    await container.access.disconnect(by, token_id)


def _imported(report: ImportReport, found: Translation) -> TableImportOut:
    return TableImportOut(
        read=ReadOut.of(found),
        report=ImportReportOut.model_validate(report, from_attributes=True),
    )
