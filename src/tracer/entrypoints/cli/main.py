"""The ``tracer`` command.

tracer serve [--reload]            run the HTTP API
tracer worker                      deliver events and run disruption cases
tracer outbox replay <event-id> --reason "..."    give a dead-lettered event a fresh start
tracer ontology publish-core       publish the core ontology from code (no-op if unchanged)
tracer tenant create --name "Acme" --namespace acme          a new customer
tracer token issue --tenant <id> --name "Ada" --role admin   access for a person
tracer import <file.json> --tenant <id>                      master data from an ERP export
tracer demo                                                  load the demo company
"""

import argparse
import asyncio
import contextlib
import getpass
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from uuid import UUID

import uvicorn
from pydantic import ValidationError

from tracer.entrypoints.cli.ontology import publish_core
from tracer.entrypoints.cli.tenants import (
    DEMO_TENANT,
    create_tenant,
    import_file,
    issue_token,
    load_demo,
)
from tracer.entrypoints.workers.worker import replay_dead_event, run_worker
from tracer.modules.governance.domain.access import Role
from tracer.platform.configuration.settings import Settings, load_settings
from tracer.platform.database.tenancy import every_tenant
from tracer.platform.observability.logging import configure_logging
from tracer.shared.errors import DomainError
from tracer.shared.identifiers import TenantId


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tracer")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the HTTP API")
    serve.add_argument("--reload", action="store_true", help="restart on code changes (dev)")
    commands.add_parser("worker", help="deliver events and run disruption cases")
    outbox = commands.add_parser("outbox", help="operate the outbox")
    outbox_commands = outbox.add_subparsers(dest="outbox_command", required=True)
    replay = outbox_commands.add_parser("replay", help="retry a dead-lettered event")
    replay.add_argument("event_id", type=UUID)
    replay.add_argument("--reason", required=True, help="why it is safe to retry now (audited)")
    ontology = commands.add_parser("ontology", help="manage the ontology")
    ontology_commands = ontology.add_subparsers(dest="ontology_command", required=True)
    ontology_commands.add_parser("publish-core", help="publish the core ontology from code")
    tenant = commands.add_parser("tenant", help="manage tenants")
    tenant_commands = tenant.add_subparsers(dest="tenant_command", required=True)
    create = tenant_commands.add_parser("create", help="add a customer")
    create.add_argument("--name", required=True)
    create.add_argument("--namespace", required=True, help="prefix of its own ontology keys")
    token = commands.add_parser("token", help="manage API tokens")
    token_commands = token.add_subparsers(dest="token_command", required=True)
    issue = token_commands.add_parser("issue", help="give a person access")
    issue.add_argument("--tenant", required=True)
    issue.add_argument("--name", required=True)
    issue.add_argument("--role", required=True, choices=[r.value for r in Role])
    load = commands.add_parser("import", help="import master data (JSON)")
    load.add_argument("file", type=Path)
    load.add_argument("--tenant", required=True)
    demo = commands.add_parser("demo", help="load the demo company")
    demo.add_argument("--tenant", default=str(DEMO_TENANT), help="another copy, for this tenant id")
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
    except ValidationError as exc:
        sys.stderr.write(f"Invalid configuration (environment or env/.env):\n{exc}\n")
        return 1

    configure_logging(settings.log_level, settings.log_format)
    try:
        # The operator's own tools see everything. The server and the worker name one tenant at a
        # time, and must not inherit more.
        serving = args.command in ("serve", "worker")
        with contextlib.nullcontext() if serving else every_tenant():
            return _run(args, settings)
    except DomainError as error:
        sys.stderr.write(f"{error}\n")
        return 1


def _run(args: argparse.Namespace, settings: Settings) -> int:
    match args.command:
        case "serve":
            uvicorn.run(
                "tracer.entrypoints.http.app:build_app",
                factory=True,
                host=settings.http_host,
                port=settings.http_port,
                reload=args.reload,
                workers=None if args.reload else settings.http_processes,
                log_config=None,  # keep our logging configuration
                access_log=False,  # the request middleware logs requests
            )
        case "worker":
            with contextlib.suppress(KeyboardInterrupt):  # Ctrl+C is the normal way to stop
                asyncio.run(run_worker(settings), loop_factory=_worker_loop())
        case "ontology":
            return asyncio.run(publish_core(settings))
        case "tenant":
            return asyncio.run(create_tenant(settings, args.name, args.namespace))
        case "token":
            return asyncio.run(issue_token(settings, args.tenant, args.name, args.role))
        case "import":
            return asyncio.run(import_file(settings, args.tenant, args.file))
        case "demo":
            return asyncio.run(load_demo(settings, TenantId.parse(args.tenant)))
        case "outbox":
            replayed = asyncio.run(
                replay_dead_event(
                    settings, args.event_id, actor=getpass.getuser(), reason=args.reason
                )
            )
            if not replayed:
                sys.stderr.write(f"event {args.event_id} is not dead-lettered; nothing replayed\n")
                return 1
    return 0


def _worker_loop() -> Callable[[], asyncio.AbstractEventLoop] | None:
    """psycopg (LangGraph's checkpoints) cannot use Windows' default event loop."""
    return asyncio.SelectorEventLoop if sys.platform == "win32" else None


if __name__ == "__main__":
    raise SystemExit(main())
