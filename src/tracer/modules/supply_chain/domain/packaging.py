"""Product-specific packaging conversion.

How many units a pallet or box holds is a fact about one product, not a law of units: a
pallet of product P9 may hold 48 boxes while a pallet of P12 holds 20. So this conversion is
given the packages of its product; ``Quantity.convert_to`` never guesses them.
"""

from collections.abc import Mapping

from tracer.shared.errors import IncompatibleUnitsError
from tracer.shared.quantity import Quantity, UnitOfMeasure


def in_unit(quantity: Quantity, unit: UnitOfMeasure, contents: Mapping[str, Quantity]) -> Quantity:
    """3 PALLET -> 144 EACH, 1500 G -> 1.5 KG, 48 EACH -> 1 PALLET. ``contents``: package code ->
    what one of it holds. Refused if nobody said what a package holds, or if the result would be
    part of a piece."""
    if quantity.unit == unit:
        return quantity
    if quantity.unit.code in contents:
        return in_unit(_unpacked(quantity, contents), unit, _without(contents, quantity.unit))
    if unit.code in contents:
        one = in_unit(Quantity.of(1, unit), quantity.unit, contents)
        return Quantity(quantity.amount / one.amount, unit)
    if quantity.unit.factor_to_base is None or unit.factor_to_base is None:
        raise IncompatibleUnitsError(quantity.unit.code, unit.code)
    return quantity.convert_to(unit)


def _unpacked(quantity: Quantity, contents: Mapping[str, Quantity]) -> Quantity:
    inside = contents[quantity.unit.code]
    return Quantity(quantity.amount * inside.amount, inside.unit)


def _without(contents: Mapping[str, Quantity], package: UnitOfMeasure) -> dict[str, Quantity]:
    """A pallet of boxes of pallets ends here instead of never."""
    return {code: inside for code, inside in contents.items() if code != package.code}
