"""Пересчет защищенного плана при смещении двух этапов исполнения"""

from r146 import feed

GRID = (0, 1, 10, 100)
FEE_BP = 10
K = 1
LIMITS = ("D1", "D2", "name", "stock")


def _trial(row, slip_bp):
    if type(slip_bp) is not int or slip_bp not in GRID:
        raise ValueError("SLIP_GRID")
    sized = feed.size(row, K, feed.SHOCK, FEE_BP, slip_bp)
    original = row["guard"]
    z = feed.sale_cost(FEE_BP, slip_bp)
    fixed = None if original is None else feed.point(row, original["scale"], FEE_BP, slip_bp)
    slacks = None if fixed is None else feed.slacks(row, fixed, K, feed.SHOCK, z)
    return sized, fixed, slacks


def reprice(row, slip_bp):
    """Допустимый план и худший запас исходных номиналов"""
    sized, _, slacks = _trial(row, slip_bp)
    plan = sized["plan"]
    return {
        "status": sized["status"],
        "scale": None if plan is None else plan["scale"],
        "stock": None if plan is None else plan["stock"],
        "fixed_min": None if slacks is None else min(slacks),
    }
