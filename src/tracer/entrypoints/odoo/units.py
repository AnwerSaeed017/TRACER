"""Odoo's units of measure in TRACER's. Names can be translated or changed; the ids that Odoo gave
its own units stay, and any other unit is known by its ratio to one of them."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from tracer.entrypoints.connector import Measure, Row
from tracer.entrypoints.odoo.client import Odoo

_KNOWN: Final = {
    "product_uom_unit": "EACH",
    "product_uom_dozen": "DOZEN",
    "product_uom_kgm": "KG",
    "product_uom_gram": "G",
    "product_uom_ton": "TONNE",
    "product_uom_lb": "LB",
    "product_uom_oz": "OZ",
    "product_uom_meter": "M",
    "product_uom_cm": "CM",
    "product_uom_inch": "IN",
    "product_uom_foot": "FT",
    "uom_square_meter": "M2",
    "uom_square_foot": "FT2",
    "product_uom_litre": "L",
    "product_uom_gal": "GAL",
}


@dataclass(frozen=True, slots=True)
class Units:
    measures: Mapping[int, Measure]  # by Odoo's number; a unit TRACER cannot express is missing
    sizes: Mapping[int, Decimal]  # against the reference unit of its own category

    def convert(self, amount: float, start: int, end: int) -> float:
        return float(Decimal(str(amount)) * self.sizes[start] / self.sizes[end])


async def units_of(odoo: Odoo) -> Units:
    rows = await odoo.rows("uom.uom", [], "category_id", "factor_inv")
    ids = await odoo.rows(
        "ir.model.data", [("module", "=", "uom"), ("model", "=", "uom.uom")], "name", "res_id"
    )
    named = {i["res_id"]: _KNOWN[i["name"]] for i in ids if i["name"] in _KNOWN}
    sizes = {u["id"]: round(Decimal(str(u["factor_inv"])), 6) for u in rows}
    anchors: dict[int, Row] = {}  # category -> its known unit nearest to the reference
    for unit in sorted(rows, key=lambda u: abs(sizes[u["id"]] - 1)):
        if unit["id"] in named:
            anchors.setdefault(unit["category_id"][0], unit)
    measures = {}
    for unit in rows:
        number, anchor = unit["id"], anchors.get(unit["category_id"][0])
        if number in named:
            measures[number] = Measure(named[number])
        elif anchor and sizes[number]:
            measures[number] = Measure(named[anchor["id"]], sizes[number] / sizes[anchor["id"]])
    return Units(measures, sizes)
