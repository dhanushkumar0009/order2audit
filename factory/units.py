"""Unit conversion.

Each unit belongs to a dimension (mass, volume, count). Inside a dimension we convert
through a base unit using exact Decimal factors, so there is no float drift.
A carton is a special case: how many packets it holds depends on the product,
so the caller passes `per_carton`.
"""
from decimal import Decimal

D = Decimal

# unit -> (dimension, factor to the dimension's base unit)
UNITS = {
    "kg": ("mass", D("1000")),   # base = g
    "g": ("mass", D("1")),
    "L": ("volume", D("1000")),  # base = ml
    "ml": ("volume", D("1")),
    "pcs": ("count", D("1")),    # base = one piece / packet
    "pkt": ("count", D("1")),
    "ctn": ("count", None),      # factor comes from per_carton
}


class UnitError(ValueError):
    pass


def convert(qty, from_unit, to_unit, per_carton=None):
    """Convert qty from one unit to another. Raises UnitError for incompatible units."""
    qty = D(qty)
    if from_unit == to_unit:
        return qty
    if from_unit not in UNITS or to_unit not in UNITS:
        raise UnitError(f"Unknown unit: {from_unit} or {to_unit}")
    dim_from, f_from = UNITS[from_unit]
    dim_to, f_to = UNITS[to_unit]
    if dim_from != dim_to:
        raise UnitError(f"Cannot convert {from_unit} to {to_unit}")
    if from_unit == "ctn":
        if not per_carton:
            raise UnitError("per_carton is needed to convert cartons")
        f_from = D(per_carton)
    if to_unit == "ctn":
        if not per_carton:
            raise UnitError("per_carton is needed to convert cartons")
        f_to = D(per_carton)
    return qty * f_from / f_to


def compatible_units(unit):
    """Units that can be converted to `unit` (used to fill drop-downs)."""
    dim = UNITS[unit][0]
    return [u for u, (d, _) in UNITS.items() if d == dim]
