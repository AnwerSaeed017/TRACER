"""Odoo's external API: one JSON-RPC call per database transaction."""

from collections.abc import Mapping, Sequence
from typing import Any, Final

import httpx2

from tracer.entrypoints.connector import RefusedError, Row

MODULE: Final = "tracer"  # the namespace of the external ids this connector gives


class OdooError(RefusedError):
    """Odoo answered, and the answer is no: nothing was changed."""


class Odoo:
    def __init__(
        self, client: httpx2.AsyncClient, *, database: str, login: str, password: str
    ) -> None:
        self._client = client
        self._database, self._login, self._password = database, login, password
        self._user = 0

    async def call(self, model: str, method: str, *args: Any, **options: Any) -> Any:
        if not self._user:
            answer = await self._send(
                "common", "authenticate", self._database, self._login, self._password, {}
            )
            if not answer:
                raise OdooError("Odoo does not accept the login of the connector")
            self._user = answer
        return await self._send(
            "object", "execute_kw", self._database, self._user, self._password,
            model, method, args, options,
        )  # fmt: skip

    async def rows(self, model: str, domain: Sequence[Any], *fields: str) -> list[Row]:
        found: list[Row] = await self.call(model, "search_read", list(domain), fields=fields)
        return found

    async def company(self) -> tuple[int, str]:
        """The company the connector's user is signed in to, and its currency."""
        await self.call("res.users", "context_get")
        [user] = await self.call("res.users", "read", [self._user], ["company_id"])
        number = int(user["company_id"][0])
        [company] = await self.call("res.company", "read", [number], ["currency_id"])
        return number, str(company["currency_id"][1])

    async def create_once(self, key: str, model: str, values: Mapping[str, Any]) -> int:
        """Create a record together with its external id, in one transaction.

        The id is unique in Odoo's database: the same key can never create a second record, even
        if an earlier call is still running. ``values`` uses Odoo's import paths:
        ``partner_id/.id`` links by database id, ``order_line/product_qty`` is a field of a line.
        """
        answer = await self.call(
            model, "load", ["id", *values], [[f"{MODULE}.{key}", *map(str, values.values())]],
            context={"mode": "update", "noupdate": True},  # what exists stays as it is
        )  # fmt: skip
        if not answer["ids"]:
            raise OdooError("; ".join(str(m["message"]) for m in answer["messages"]))
        return int(answer["ids"][0])

    async def created(self, key: str) -> tuple[str, int] | None:
        """(model, id) of what this key created."""
        try:
            model, record = await self.call("ir.model.data", "check_object_reference", MODULE, key)
        except OdooError:  # Odoo's way of saying that it does not know the id
            return None
        return (model, record) if record else None

    async def _send(self, service: str, method: str, *args: Any) -> Any:
        response = await self._client.post(
            "/jsonrpc",
            json={
                "jsonrpc": "2.0",
                "method": "call",
                "params": {"service": service, "method": method, "args": args},
            },
        )
        response.raise_for_status()
        body = response.json()
        if error := body.get("error"):
            data = error.get("data") or {}
            raise OdooError(str(data.get("message") or error.get("message"))[:300])
        return body.get("result")  # left out when the method returns nothing
