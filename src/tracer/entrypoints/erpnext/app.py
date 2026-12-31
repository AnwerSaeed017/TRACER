"""TRACER's connector for ERPNext 15: exports what TRACER must know, carries out what it decides.

The other settings are those of every connector: ``tracer.entrypoints.connector``.

    ERPNEXT_URL                           where
    ERPNEXT_KEY, ERPNEXT_SECRET           of the connector's user (User, Settings, API Access)
    ERPNEXT_COMPANY                       one company; another one is another connector
    ERPNEXT_SITE                          only if the address does not say which site is meant
    SAME_PLACE                            warehouses that are part of another one, as JSON:
                                          {"Finished Goods - AC": "Stores - AC"}

The connector adds one field to five document types when it writes for the first time; its user
needs the role System Manager until then. To reserve stock, "Enable Stock Reservation" has to be
on in the Stock Settings; otherwise the case says so.

Run: uvicorn --factory tracer.entrypoints.erpnext.app:create_connector --port 8200
"""

from datetime import UTC, datetime

import httpx2
from fastapi import FastAPI
from pydantic import SecretStr

from tracer.entrypoints.connector import Export, create_app
from tracer.entrypoints.erpnext.client import ErpNext
from tracer.entrypoints.erpnext.export import ErpNextSettings, export
from tracer.entrypoints.erpnext.operations import Operations


class ErpNextAccess(ErpNextSettings):
    erpnext_url: str
    erpnext_key: SecretStr
    erpnext_secret: SecretStr
    erpnext_site: str = ""


class ErpNextSystem(Operations):
    async def export(self) -> Export:
        return await export(self._erpnext, datetime.now(UTC), known=self._settings)


def create_connector(settings: ErpNextAccess | None = None) -> FastAPI:
    settings = settings or ErpNextAccess()
    key, secret = settings.erpnext_key, settings.erpnext_secret
    headers = {"Authorization": f"token {key.get_secret_value()}:{secret.get_secret_value()}"}
    if settings.erpnext_site:
        headers["X-Frappe-Site-Name"] = settings.erpnext_site
    client = httpx2.AsyncClient(base_url=settings.erpnext_url, headers=headers, timeout=60)
    return create_app("ERPNext", ErpNextSystem(ErpNext(client), settings), client, settings)
