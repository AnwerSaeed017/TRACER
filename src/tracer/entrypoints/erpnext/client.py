"""ERPNext's REST API (Frappe). Every call is one database transaction."""

import json
from collections.abc import Mapping, Sequence
from html import unescape
from re import sub
from typing import Any, Final

import httpx2

from tracer.entrypoints.connector import RefusedError, Row

KEY: Final = "tracer_key"  # the field this connector adds, unique in ERPNext's own database
NOTE: Final = "tracer_note"  # what a change is, for whoever has to finish it
KEYED: Final = (
    "ToDo", "Purchase Order", "Work Order", "Material Request", "Stock Reservation Entry",
)  # fmt: skip
SUBMITTED: Final = 1
CANCELLED: Final = 2


class ErpNextError(RefusedError):
    """ERPNext answered, and the answer is no: nothing was changed."""


class ErpNext:
    def __init__(self, client: httpx2.AsyncClient) -> None:
        self._client = client
        self._ready = False

    async def rows(
        self, doctype: str, filters: Sequence[Any], *fields: str, of: str | None = None
    ) -> list[Row]:
        """``of``: the document that these lines are a table of."""
        found: list[Row] = await self._call(
            "POST", "/api/method/frappe.client.get_list",
            {"doctype": doctype, "filters": json.dumps(list(filters)),
             "fields": json.dumps(["name", *fields]), "limit_page_length": 0,
             "order_by": "creation asc"} | ({"parent": of} if of else {}),
        )  # fmt: skip
        return found

    async def setting(self, doctype: str, field: str) -> Any:
        found = await self._call(
            "POST", "/api/method/frappe.client.get_single_value",
            {"doctype": doctype, "field": field},
        )  # fmt: skip
        return found

    async def create_once(self, key: str, doctype: str, values: Mapping[str, Any]) -> str:
        """Create a document, submitted if ``docstatus`` says so, with its key in one transaction.
        The key is unique in ERPNext's database: it can never create a second one."""
        await self._prepare()
        return await self.create_new(doctype, {**values, KEY: key})

    async def create_new(self, doctype: str, values: Mapping[str, Any]) -> str:
        created = await self._call("POST", f"/api/resource/{doctype}", values)
        return str(created["name"])

    async def created(self, key: str) -> tuple[str, Row] | None:
        """Doctype and document of what this key created."""
        await self._prepare()
        for doctype in KEYED:
            fields = ("status", NOTE, "reference_name") if doctype == "ToDo" else ("docstatus",)
            if found := await self.rows(doctype, [[KEY, "=", key]], *fields):
                return doctype, found[0]
        return None

    async def update(self, doctype: str, name: str, values: Mapping[str, Any]) -> None:
        await self._call("PUT", f"/api/resource/{doctype}/{name}", values)

    async def run(self, method: str, **values: Any) -> None:
        """What a button of ERPNext does."""
        await self._call("POST", f"/api/method/{method}", values)

    async def delete(self, doctype: str, name: str) -> None:
        await self._call("DELETE", f"/api/resource/{doctype}/{name}", None)

    async def _prepare(self) -> None:
        """The fields this connector needs, added the first time it writes anything."""
        if self._ready:
            return
        wanted = [(doctype, KEY) for doctype in KEYED] + [("ToDo", NOTE)]
        there = {
            (f["dt"], f["fieldname"])
            for f in await self.rows(
                "Custom Field", [["fieldname", "in", [KEY, NOTE]]], "dt", "fieldname"
            )
        }
        for doctype, name in wanted:
            if (doctype, name) not in there:
                await self._call("POST", "/api/resource/Custom Field", {
                    "dt": doctype, "fieldname": name, "label": name.replace("_", " ").title(),
                    "fieldtype": "Data" if name == KEY else "Small Text",
                    "unique": int(name == KEY), "no_copy": 1, "read_only": 1, "hidden": 1,
                    "allow_on_submit": 0,
                })  # fmt: skip
        self._ready = True

    async def _call(self, method: str, path: str, body: Any) -> Any:
        response = await self._client.request(method, path, json=body)
        if response.status_code in (403, 404, 409, 417):  # how Frappe says no
            raise ErpNextError(_reason(response))
        response.raise_for_status()
        answer = response.json()
        return answer.get("message", answer.get("data"))


def _reason(response: httpx2.Response) -> str:
    """The sentence a person would have seen on the screen."""
    try:
        body = response.json()
        shown = [json.loads(m)["message"] for m in json.loads(body.get("_server_messages", "[]"))]
        text = shown[-1] if shown else str(body.get("exception") or body.get("exc_type") or "")
    except (ValueError, KeyError, TypeError):
        text = ""
    return unescape(sub(r"<[^>]+>", "", text))[:300] or f"ERPNext refused ({response.status_code})"
