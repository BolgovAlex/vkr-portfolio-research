"""Связь с принятыми агрегатами, без потока исходов"""

import csv
import json
import re
from math import isclose

from .api import require


def data(path):
    return json.loads(path.read_text(encoding="utf-8"))


def table(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def published_scores(text):
    def number(x):
        return float(x.replace(",", "."))

    rows = []
    for line in text.splitlines():
        if line.startswith(("| 5% |", "| 50% |", "| 95% |")):
            q, h, b, delta = [v.strip() for v in line.split("|")[1:5]]
            rows.append(dict(level=q, H=number(h), B=number(b), B_minus_H=number(delta)))
    mean = re.search(r"составило ([-0-9,]+) б\.п\. для H и ([-0-9,]+) б\.п\. для B", text)
    if mean is None or len(rows) != 3:
        raise ValueError("LOSS_TABLE")
    h, b = [number(v) for v in mean.groups()]
    rows.append(dict(level="MEAN", H=h, B=b, B_minus_H=round(b-h, 3)))
    require(all(abs(row["B"]-row["H"]-row["B_minus_H"]) < .00101 for row in rows), "LOSS_ROUND")
    return rows


def reconcile(hq, signals, facts, block):
    r131 = hq / "r131/acceptance/output"
    r132 = hq / "r132/acceptance/output"
    prior = data(r131 / "summary.json")
    cash = data(r132 / "summary.json")["cash"]
    old_calendar = table(r131 / "calendar.csv")
    model = {(row["day"], row["book"]):(row["ready"] == "True", row["prior"]) for row in old_calendar}
    require(len(model) == len(signals) == len(old_calendar)
            and all(model[s["day"], s["book"]] == (bool(s["ready"]), s["prior"])
                    for s in signals), "CALENDAR_131")
    require(facts["ready"] == prior["controls"]["eligible"]
            and facts["cash"] == cash["all"]["signals"], "COUNTS_131_132")
    long_block = cash["long_block"]
    require((block["start"], block["last"], block["end"], block["months"]) ==
            (long_block["first"], long_block["last"], long_block["end"], long_block["signals"]),
            "BLOCK_132")
    scores = published_scores((hq / "r131/results/astra/output/section.md").read_text(encoding="utf-8"))
    leaders = table(r132 / "leaders.csv")
    comparison = []
    for kind in ("strict", "flat"):
        result = prior[kind]
        books = result["books"]
        end = books["H"]["last"]
        reference = {k:books[k]["nav"] for k in "HBME"}
        for case, slip in (("FIXED", 0), ("LIMIT", 0), ("FIXED", 50)):
            row, = [v for v in leaders if v["end"] == end and v["case"] == case and
                    v["fee_bp"] == "3" and v["slip_bp"] == str(slip)]
            nav = {k:float(row[k]) for k in "HBME"}
            if case == "FIXED" and not slip:
                require(all(isclose(nav[k], reference[k], rel_tol=1e-9) for k in nav), "NAV_131_132")
                nav = reference
            require(" > ".join(sorted(nav, key=lambda k:-nav[k])) == row["order"], "LEADER")
            comparison.append(dict(end=end, horizon=kind.upper(), months=result["months"],
                                   case="R131" if case == "FIXED" and not slip else case,
                                   slip_bp=slip, commission_bp=3, order=row["order"], **nav,
                                   H_minus_M=nav["H"] - nav["M"], B_minus_H=nav["B"] - nav["H"]))
    return dict(loss_bp=scores, scored=facts["feature_rows"]-prior["controls"]["missing"],
                unavailable=prior["controls"]["missing"], capital=comparison,
                strict_months=prior["strict"]["months"], strict_years=prior["strict"]["books"]["H"]["years"],
                wide_years=prior["wide_market_years"], full_cash_outcomes=cash["all"]["scenarios"]["exact"]["n"],
                cash_rows=cash["all"]["rows"], cash_known=cash["all"]["known_rows"],
                cash_unknown_weight_pct=cash["all"]["unknown_mean_capital_pct"])
