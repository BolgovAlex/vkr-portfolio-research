"""Общий набор значений глубины одного выпуска для трех альтернативных книг"""
from decimal import Decimal as D
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))

from research.hq_reviews.r40.joint import MODELS, check, index, read, save


def common():
    # Только строки с размером заявки больше нуля. Список сверяем с полным решением
    r41 = HERE.parent / "r41/results/sol_4/output/shocks.csv"
    order_rows = read(HERE.parent / "r39/inputs/decision.csv")
    orders = index(order_rows, "model", "security_id")
    check(len(orders) == 59 and all(r["signal"] == "2020-02-28" for r in order_rows), "signal")
    shocks = index(read(r41), "model", "security_id")
    check(len(shocks) == 41 and shocks.keys() == {k for k,r in orders.items() if int(r["cash_limited_signed"])},
          "one price for each nonzero change")
    groups = {}
    for (m, issue), row in shocks.items():
        qty = int(orders[m,issue]["cash_limited_signed"])
        side = "BUY" if qty > 0 else "SELL"
        check(m in MODELS and side == row["trade_side"] and abs(qty) == int(row["quantity"]), m, issue)
        unit = D(row["unit_loss_usd"])
        unit0, sizes = groups.setdefault((issue, side), (unit, {}))
        check(unit0 == unit > 0 and unit*abs(qty) == D(row["max_loss_usd"]), m, issue, "loss")
        sizes[m] = abs(qty)

    rows = []
    for (issue, side), (unit, sizes) in sorted(groups.items()):
        for depth in range(max(sizes.values())+1):
            values = dict(security_id=issue, trade_side=side, depth_shares=depth, unit_loss_usd=unit)
            for m in MODELS:
                # Один и тот же доступный объем в отдельном опыте каждой книги
                q = sizes.get(m, 0)
                values[m+"_shares"] = q
                values[m+"_loss_usd"] = max(q-depth,0)*unit
            rows.append(values)
    check(len(groups) == 19 and len(rows) == 1681, "coverage")
    return rows


if __name__ == "__main__":
    save(Path(sys.argv[1]), common())
