"""TRACER's connector for Odoo 18: exports what TRACER must know, carries out what it decides.

Tried with Odoo 18 Community (Sales, Purchase, Inventory, Manufacturing if installed; deliveries in
one step). The other settings are those of every connector: ``tracer.entrypoints.connector``.

    ODOO_URL, ODOO_DATABASE, ODOO_LOGIN   where, and as whom
    ODOO_API_KEY                          of that user (Odoo: Preferences, Account Security)

Run: uvicorn --factory tracer.entrypoints.odoo.app:create_connector --port 8200
"""

from datetime import UTC, datetime

import httpx2
from fastapi import FastAPI
from pydantic import SecretStr

from tracer.entrypoints.connector import ConnectorSettings, Export, create_app
from tracer.entrypoints.odoo.client import Odoo
from tracer.entrypoints.odoo.export import export
from tracer.entrypoints.odoo.operations import Operations


class OdooSettings(ConnectorSettings):
    odoo_url: str
    odoo_database: str
    odoo_login: str
    odoo_api_key: SecretStr


class OdooSystem(Operations):
    def __init__(self, odoo: Odoo, settings: ConnectorSettings) -> None:
        super().__init__(odoo)
        self._settings = settings

    async def export(self) -> Export:
        return await export(self._odoo, datetime.now(UTC), known=self._settings)


def create_connector(settings: OdooSettings | None = None) -> FastAPI:
    settings = settings or OdooSettings()
    client = httpx2.AsyncClient(base_url=settings.odoo_url, timeout=60)
    odoo = Odoo(
        client,
        database=settings.odoo_database,
        login=settings.odoo_login,
        password=settings.odoo_api_key.get_secret_value(),
    )
    return create_app("Odoo", OdooSystem(odoo, settings), client, settings)
