import pytest

from tracer.modules.supply_chain.domain.packaging import in_unit
from tracer.shared.errors import IncompatibleUnitsError, InvalidValueError
from tracer.shared.quantity import BOX, DOZEN, EACH, KG, LB, PALLET, G, Quantity, UnitOfMeasure

P9 = {"PALLET": Quantity.of(4, BOX), "BOX": Quantity.of(12, EACH)}
SACKS = {"BOX": Quantity.of(25, KG)}


@pytest.mark.parametrize(
    ("amount", "unit", "to", "contents", "expected"),
    [
        (3, PALLET, EACH, P9, 144),
        (3, PALLET, BOX, P9, 12),
        (96, EACH, PALLET, P9, 2),
        (24, EACH, BOX, P9, 2),
        (2, DOZEN, BOX, P9, 2),
        (4, BOX, KG, SACKS, 100),
        (50_000, G, BOX, SACKS, 2),
        (1500, G, KG, {}, "1.5"),
        (10, LB, KG, {}, "4.5359237"),
        (5, BOX, BOX, {}, 5),
    ],
)
def test_the_contents_of_a_product_decide(
    amount: int,
    unit: UnitOfMeasure,
    to: UnitOfMeasure,
    contents: dict[str, Quantity],
    expected: int,
) -> None:
    assert in_unit(Quantity.of(amount, unit), to, contents) == Quantity.of(expected, to)


def test_what_nobody_stated_is_refused() -> None:
    for unit, to in ((PALLET, EACH), (EACH, PALLET), (KG, EACH)):
        with pytest.raises(IncompatibleUnitsError):
            in_unit(Quantity.of(3, unit), to, {})
    with pytest.raises(InvalidValueError):  # one and a half boxes
        in_unit(Quantity.of(18, EACH), BOX, P9)


def test_packages_that_contain_each_other_end() -> None:
    endless = {"PALLET": Quantity.of(4, BOX), "BOX": Quantity.of(4, PALLET)}
    with pytest.raises(IncompatibleUnitsError):
        in_unit(Quantity.of(1, PALLET), EACH, endless)
