"""Onboarding a customer: ``tracer tenant create``, ``token issue``, ``import``, ``demo``."""

import getpass
import json
import sys
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from tracer.bootstrap.composition_root import Container, build_container
from tracer.entrypoints.demo.company import SOURCE_SYSTEM, rows
from tracer.entrypoints.http.schemas.master_data import MasterDataIn
from tracer.modules.governance.domain.access import Role
from tracer.modules.knowledge.application.master_data import ImportReport
from tracer.platform.configuration.settings import Settings
from tracer.shared.errors import NotFoundError
from tracer.shared.identifiers import EvidenceId, TenantId

# Fixed, so the demo can be loaded again and its webhook source configured in advance.
DEMO_TENANT: Final = TenantId.parse("7f0c1d4e-0000-4000-8000-000000000001")
DEMO_NAMESPACE: Final = "nwi"


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")


async def create_tenant(settings: Settings, name: str, namespace: str) -> int:
    container = build_container(settings)
    try:
        tenant = await container.access.create_tenant(name)
        await container.ontology_registry.adopt_core(
            tenant.id, namespace=namespace, published_by=getpass.getuser()
        )
    finally:
        await container.aclose()
    _say(f"tenant {tenant.id} created")
    return 0


async def issue_token(settings: Settings, tenant: str, name: str, role: str) -> int:
    container = build_container(settings)
    try:
        token = await container.access.issue_token(
            TenantId.parse(tenant), name=name, role=Role(role)
        )
    finally:
        await container.aclose()
    sys.stderr.write("Store it now; it is not shown again.\n")
    _say(token)
    return 0


async def import_file(settings: Settings, tenant: str, path: Path) -> int:
    content = path.read_bytes()  # noqa: ASYNC240  # a one-off command, nothing else is waiting
    try:
        data = MasterDataIn.model_validate_json(content)
    except ValidationError as error:
        sys.stderr.write(f"{path} is not valid master data:\n{error}\n")
        return 1
    container = build_container(settings)
    try:
        return _show(await data.load(container, TenantId.parse(tenant), content))
    finally:
        await container.aclose()


async def load_demo(settings: Settings, tenant: TenantId = DEMO_TENANT) -> int:
    """The demo company, twice is harmless: what is already there is left or updated."""
    container = build_container(settings)
    try:
        try:
            await container.access.tenant(tenant)
        except NotFoundError:
            await container.access.create_tenant("Northwind Industrial (demo)", tenant)
        await container.ontology_registry.adopt_core(
            tenant, namespace=DEMO_NAMESPACE, published_by=getpass.getuser()
        )
        report = await _load_demo_rows(container, tenant)
    finally:
        await container.aclose()
    _say(f"demo tenant {tenant}")
    return _show(report)


async def _load_demo_rows(container: Container, tenant: TenantId) -> ImportReport:
    entities, relations = rows(container.clock.now())
    description = json.dumps({"demo": len(entities), "at": container.clock.now().isoformat()})
    evidence = await container.archive.store(
        tenant,
        source_name=SOURCE_SYSTEM,
        media_type="application/json",
        content=description.encode(),
    )
    return await container.master_data.run(
        tenant,
        source_system=SOURCE_SYSTEM,
        entities=entities,
        relations=relations,
        evidence=EvidenceId(evidence.value),
    )


def _show(report: ImportReport) -> int:
    _say(
        f"created {report.created}, updated {report.updated}, unchanged {report.unchanged}, "
        f"rejected {report.rejected}"
    )
    for problem in report.problems:
        sys.stderr.write(f"  - {problem}\n")
    return 1 if report.rejected else 0
