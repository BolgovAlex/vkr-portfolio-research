"""Convert certified quantities to source-rule orders on the frozen state"""

import ast
from decimal import Context, Decimal as D, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F


CTX = Context(prec=40, rounding=ROUND_HALF_EVEN)
ORDER_RULE = "tools/s09/conditional_path_2020.py"


def load_source_rule(root):
    path = root / ORDER_RULE
    node, = [item for item in ast.parse(path.read_bytes()).body
             if isinstance(item, ast.FunctionDef) and item.name == "nominal_orders"]
    names = {"D": D, "ROUND_CEILING": ROUND_CEILING, "ROUND_FLOOR": ROUND_FLOOR}
    exec(compile(ast.Module(body=[node], type_ignores=[]), ORDER_RULE, "exec"), names)
    return names["nominal_orders"]


def exact_lots(case, weights):
    return {key: int(F(case["nav"]) * weight / F(case["marks"][key])) for key, weight in weights.items()}


def decimal_lots(case, weights):
    return {key: int(case["nav"] * weight / case["marks"][key]) for key, weight in weights.items()}


def packet(case, lots):
    sales, buys = [], []
    for key in sorted(lots):
        held = case["held"].get(key, D(0))
        mark = case["marks"][key]
        qty = D(lots[key]) - held
        if qty < 0:
            limit = (mark * (1 - case["band"])).quantize(D(".01"), rounding=ROUND_CEILING)
            sales.append((key, qty, limit))
        elif qty > 0:
            limit = (mark * (1 + case["band"])).quantize(D(".01"), rounding=ROUND_FLOOR)
            buys.append((key, qty, limit))
    cost = sum((qty * limit * (1 + case["fee"]) for _, qty, limit in buys), D(0))
    scale = min(D(1), case["cash"] / cost) if cost else D(1)
    reduced = [(key, D(int(qty * scale)), limit) for key, qty, limit in buys]
    return tuple(sales + [row for row in reduced if row[1]]), cost, scale


def source_packet(case, weights, source_rule):
    with localcontext(CTX):
        lots = decimal_lots(case, weights)
        orders, cost, scale = packet(case, lots)
        expected = tuple(source_rule(weights, case["marks"], case["held"], case["nav"],
                                     case["cash"], case["fee"], case["band"]))
        if orders != expected:
            raise ValueError(f'{case["day"]}: reconstructed packet differs from nominal_orders')
    return lots, orders, cost, scale


def by_name(orders):
    return {key: (qty, price) for key, qty, price in orders}


def changed_rows(before, after):
    return sum(before.get(key) != after.get(key) for key in before.keys() | after.keys())
