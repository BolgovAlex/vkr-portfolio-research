"""Наблюдаемые три книги, две ставки и два способа завершения"""

import csv
import json
from decimal import Decimal as Dec, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from io import StringIO
from pathlib import Path

SCOPE = "PREFIX_R25_R33"
DATES = ("2019-12-31", "2020-01-31", "2020-02-28")
PAIRS = ("B-H", "H-M", "B-M")
MODELS = ("B", "H", "M")
MODES = ("MARK", "EXIT")
FEES = (10, 3)
PERIODS = ("jan", "feb", "mean")
START = 100_000_000_000
PIN = "e1ed8a4066b3e7c33935e1ed5ce5e7e705a74caee06d265ce91e6b0787615c4e"
D = Q(201, 200)


def check(ok, reason):
    if not ok:
        raise ValueError(f"STOP: {reason}")


def log_bp(q, divisor=1):
    with localcontext() as ctx:
        ctx.prec = 70
        return (Dec(q.numerator) / Dec(q.denominator)).ln() * 10000 / divisor


DELTA = log_bp(D, 12)


def text(value):
    return format(value if value else Dec(0), ".18f")


def read_inputs(root):
    manifest = Path(__file__).with_name("inputs.json").read_bytes()
    check(sha256(manifest).hexdigest() == PIN, "inputs.json")
    config = json.loads(manifest)
    handoff = "research/hq_reviews/r57/inputs/handoff.sha256"
    files = {handoff: config["protocol"][handoff], **config["inputs"]}
    counts = {"daily": 246, "positions": 120, "trades": 64, "rights": 36}
    tables = {}
    for rel, digest in files.items():
        path = root / rel
        check(path.is_file(), rel)
        raw = path.read_bytes()
        check(sha256(raw).hexdigest() == digest, rel)
        if path.stem in counts:
            rows = list(csv.DictReader(StringIO(raw.decode("utf-8"))))
            check(len(rows) == counts[path.stem], rel)
            check(all(r["scope"] == SCOPE and r["model"] in MODELS for r in rows), rel)
            tables[path.stem] = rows
    return tables


def levels(tables):
    out = {}
    for k in MODELS:
        positions = [r for r in tables["positions"] if r["model"] == k]
        rights = [r for r in tables["rights"] if r["model"] == k]
        trades = [r for r in tables["trades"] if r["model"] == k]
        check(len({r["event_key"] for r in rights}) == 12, "rights")
        for b in FEES:
            days = {r["date"]: r for r in tables["daily"]
                    if r["model"] == k and int(r["fee_bp"]) == b}
            check(len(days) == 41 and int(days[DATES[0]]["nav_micro"]) == START, "initial")
            check(days[DATES[2]]["status"] == "FIXED", "funding")
            values = []
            for date in DATES[1:]:
                day = days[date]
                units = sum(int(p["shares"]) * int(p["cents"]) for p in positions if p["date"] == date)
                check(units * 10000 == int(day["equity_micro"]), "equity")
                check(int(day["pending_micro"]) == 0, "settlement")
                amount = int(day["nav_micro"])
                check(amount == int(day["cash_micro"]) + int(day["rights_micro"]) + units * 10000, "NAV")
                # Сверка суммы без повторного списания комиссий и без повторного дохода от погашений
                grants = sum(int(r["grant_micro"]) for r in rights if r["ex"] <= date)
                paid = sum((int(t["signed_qty"]) * 10000 + b * abs(int(t["signed_qty"])))
                           * int(t["price_cents"]) for t in trades if t["execution"] <= date)
                check(amount == START + grants + units * 10000 - paid, "cash flows")
                values.append((amount, units))
            (jan, _), (mark, terminal) = values
            for mode in MODES:
                cost = terminal * b if mode == "EXIT" else 0
                check(mark > cost and jan > 0, "positive")
                out[b, mode, k] = dict(scope=SCOPE, fee_bp=b, mode=mode, model=k, status="FIXED",
                    initial_micro=START, jan_micro=jan, mark_micro=mark,
                    exit_cost_micro=cost, end_micro=mark-cost)
    return out


def effects(accounts):
    out, factors = [], {}
    for b in FEES:
        for mode in MODES:
            for pair in PAIRS:
                x, y = (accounts[b, mode, k] for k in pair.split("-"))
                j = Q(x["jan_micro"], y["jan_micro"])
                t = Q(x["end_micro"], y["end_micro"])
                ratios = {"jan": j, "feb": t/j, "mean": t}
                row: dict = dict(scope=SCOPE, fee_bp=b, mode=mode, pair=pair, status="FIXED",
                                 jan_gap_micro=x["jan_micro"] - y["jan_micro"],
                                 end_gap_micro=x["end_micro"] - y["end_micro"])
                for period, ratio in ratios.items():
                    divisor = 2 if period == "mean" else 1
                    factors[b, mode, pair, period] = ratio
                    row[period + "_bp"] = text(log_bp(ratio, divisor))
                row.update(jan_ratio=j, feb_ratio=t/j, total_ratio=t)
                out.append(row)
            for period in PERIODS:
                p, a, d = (factors[b, mode, pair, period] for pair in PAIRS)
                check(p * a == d, "path identity")
    return out, factors


def sensitivity(factors):
    for pair in PAIRS:
        for period in PERIODS:
            base, exit_only, fee_only, both = (factors[b, mode, pair, period]
                                               for b in FEES for mode in MODES)
            fee = fee_only / base
            ending = exit_only / base
            interaction = (both * base) / (fee_only * exit_only)
            check(fee * ending * interaction == both / base, "sensitivity")
            divisor = 2 if period == "mean" else 1
            effects_q = dict(base=base, both=both, difference=both / base,
                fee_first=fee, exit_second=both / fee_only,
                exit_first=ending, fee_second=both / exit_only, interaction=interaction)
            row = dict(scope=SCOPE, fee_bp=10, mode="MARK", pair=pair, period=period,
                       alternative_fee_bp=3, alternative_mode="EXIT", status="FIXED")
            for label, ratio in effects_q.items():
                row[label + "_bp"] = text(log_bp(ratio, divisor))
            for name in ("fee", "exit"):
                product = effects_q[name + "_first"] * effects_q[name + "_second"]
                row[name + "_average_bp"] = text(log_bp(product, 2 * divisor))
            yield row
