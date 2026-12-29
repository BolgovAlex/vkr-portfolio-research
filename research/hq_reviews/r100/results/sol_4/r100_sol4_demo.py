"""Автономное демо на тех же архивных числах"""

import json
from pathlib import Path

from r100_sol4_inputs import MODELS, YEARS
from r100_sol4_math import FEES, SLIPPAGE, START, text


def render_demo(months, close_rows: list[dict]) -> str:
    blocked = {}
    for row in close_rows:
        if row["status"] == "STOP":
            key = row["year"], row["model"], row["month"]
            blocked.setdefault(key, []).append([row["b"], row["f"]])
    rows = {
        f"{y}/{model}/{m}": {
            "date": month.date, "prevDate": month.previous_date, "prevNav": text(month.previous_nav),
            "nav": text(month.nav), "cash": text(month.cash), "sales": text(month.sales),
            "rights": text(month.rights), "stocks": text(month.stocks), "stopRates": blocked.get((y, model, m), []),
        }
        for (y, model, m), month in months.items()
    }
    data = {"rows": rows, "years": YEARS, "models": MODELS, "b": SLIPPAGE, "f": FEES, "start": text(START)}
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).replace("<", "\\u003c")
    template = Path(__file__).with_name("r100_sol4_demo.html").read_text(encoding="utf-8")
    return template.replace("__R100_DEMO_DATA__", encoded)
