"""Вымышленный пакет на постоянных 100 000 USD"""

from fractions import Fraction

if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r138.results.sol_4.api import V, VARIANTS, prepare, round_package


def fixed(amount, digits=6):
    """Округление только для отображения точной дроби"""
    scaled = round(amount * 10 ** digits)
    sign = "-" if scaled < 0 else ""
    whole, fraction = divmod(abs(scaled), 10 ** digits)
    return f"{sign}{whole}.{fraction:0{digits}d}" if digits else f"{sign}{whole}"


def example_input():
    from r138.feed import simple

    c, e, w = ("0.01005", "0.02"), "0.96499009505", ("0.015", "0")
    return {
        "c": c, "e": e, "w": w, "v": simple(c, e, w, exact=True)["v"],
        "prices": (Fraction(10), Fraction(20)),
    }


def example():
    data = prepare(example_input())
    ledger, rows = {}, []
    for variant in VARIANTS:
        p = round_package(data, variant)
        ledger[variant] = {
            "opening_usd": fixed(p.opening), "paid_usd": fixed(p.paid),
            "free_usd": fixed(p.free), "pending_usd": fixed(p.pending),
            "stock_usd": fixed(p.stock), "costs_usd": fixed(p.costs),
            "nav_usd": fixed(p.nav), "forced_sale_mark_usd": fixed(p.forced_sale_mark),
            "funded": p.funded, "capped": p.capped,
        }
        rows.extend({
            "variant": variant, "line": line, "price_usd": fixed(price, 2),
            "before": old, "target": new, "signed_order": qty,
        } for line, price, old, new, qty in zip(
            ("Учебная A", "Учебная B"), data.prices, p.before, p.target, p.delta, strict=True,
        ))
    return {"source": "SYNTHETIC_ONLY", "capital_usd": V, "orders": rows, "ledger": ledger}


if __name__ == "__main__":
    print(json.dumps(example(), ensure_ascii=False, indent=2))
