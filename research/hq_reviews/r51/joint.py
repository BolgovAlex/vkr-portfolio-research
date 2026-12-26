"""Совместный расчет R50 по опубликованным таблицам и вкладам штаба."""
from fractions import Fraction as F
import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r50"
MODELS = "HBM"
PERIODS = {"WHOLE": (0, 40), "JAN": (0, 21), "FEB": (21, 40)}


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def by(owner, table, keys):
    directory = (BASE if owner == "base" else HERE) / "inputs"
    if owner not in ("base", "hq"):
        directory = BASE / "results" / owner / "output"
    data = {}
    with (directory / (table + ".csv")).open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            key = tuple(r[k] for k in keys.split())
            require(r["scope"] == "PREFIX_R25_R33" and key not in data, table, key)
            data[key] = r
    return data


def days():
    fees = by("sol_4", "shortfall", "model execution security_id")
    trades = by("base", "trades", "model execution security_id")
    require(fees.keys() == trades.keys() and len(fees) == 64, "execution keys")
    for k, trade in trades.items():
        require(all(fees[k][field] == value for field, value in trade.items()
                    if field != "held"), k)
    daily = by("sol_2", "daily", "model date")
    income = by("sol_3", "rights_daily", "model date")
    contrib = by("hq", "contributions", "model date")
    levels = by("base", "panel", "model date")
    require(levels.keys() == income.keys() and len(levels) == 123, "rights")
    require(daily.keys() == contrib.keys() and len(daily) == 120, "positions")
    for k, row in daily.items():
        flows = [f for key, f in fees.items() if key[:2] == k]
        right, part = income[k], contrib[k]
        require(int(row["executions"]) == len(flows) and
                row["end_nav_micro"] == levels[k]["nav_micro"] and
                int(row["turnover_micro"]) == sum(int(f["execution_notional_micro"]) for f in flows)
                and int(row["commission_micro"]) == sum(int(f["commission_micro"]) for f in flows)
                == -int(part["commission_micro"]), k, "fills")
        require(row["stock_micro"] == part["price_micro"] and
                row["rights_micro"] == part["entitlement_micro"] == right["grants_micro"] and
                row["conditional_payment_micro"] == right["payments_micro"] and
                row["proceeds_settled_micro"] == right["released_sales_micro"] and
                right["open_rights_micro"] == levels[k]["rights_micro"], k, "rights")
    funds = by("sol_3", "liquidity", "model signal")
    require(len(funds) == 6, "reserve")
    for key, row in funds.items():
        require(row["modeled_cash_micro"] == levels[key]["cash_micro"], key)
        if key[1] == "2020-01-31":
            amount = sum(int(r["buy_limit_reserve_micro"]) for r in fees.values()
                         if (r["model"], r["signal"]) == key)
            require(amount == int(row["limit_buy_reserve_micro"]), key, "reserve")


def comparison():
    metrics = by("sol_2", "metrics", "period model")
    scale = by("sol_1", "scale", "period model")
    spent = by("sol_4", "shortfall_summary", "period model side")
    income = by("sol_3", "period_income", "period model")
    for p in PERIODS:
        for m in MODELS:
            perf, cost = metrics[p, m], spent[p, m, "ALL"]
            require(perf["turnover_micro"] == cost["execution_notional_micro"] and
                    perf["commission_micro"] == cost["commission_micro"] and
                    int(perf["end_micro"]) - int(perf["start_micro"]) ==
                    int(income[p, m]["nav_gain_micro"]), p, m)
            if m == "M":
                continue
            s = scale[p, m]
            for label, series in [("raw", perf), ("m", metrics[p, "M"])]:
                for key, field in [("growth", "growth_ratio"), ("drawdown", "max_drawdown_ratio"),
                                   ("turnover", "turnover_ratio")]:
                    require(F(s[label + "_" + key]) == F(series[field]), p, m, label, key)
            require(F(s["turnover_at_joint"]) <= F(s["m_turnover"]) and
                    F(s["drawdown_at_joint"]) <= F(s["m_drawdown"]), p, m, "joint limits")
    log = by("hq", "pairs", "period pair")
    astra = by("astra", "parts", "part pair")
    pairs = by("sol_2", "pairs", "period pair")
    costs = by("sol_4", "pair_cost_summary", "period pair")
    gaps = by("sol_4", "thresholds", "period pair surcharge")
    for p in PERIODS:
        for pair in ("B-H", "H-M", "B-M"):
            key = (p, pair)
            a, b = pair.split("-")
            x, y = metrics[p, a], metrics[p, b]
            r = pairs[key]
            require(F(log[key]["factor"]) == F(r["log_argument_ratio"]) ==
                    F(astra[key]["ratio"]) and log[key]["total_bp"] == r["log_growth_difference_bp"]
                    == astra[key]["gap_bp"], key, "log")
            extra = gaps[p, pair, "TURNOVER_BP"]
            require(F(r["growth_difference_ratio"]) == F(extra["initial_return_gap"]) and
                    F(extra["cost_gap_per_unit"]) ==
                    (F(x["turnover_ratio"]) - F(y["turnover_ratio"])) / 10000, key, "cost")
            require(int(costs[key]["shortfall_delta_micro"]) ==
                    int(spent[p, a, "ALL"]["total_shortfall_micro"]) -
                    int(spent[p, b, "ALL"]["total_shortfall_micro"]), key, "total")


if __name__ == "__main__":
    days()
    comparison()
    print("MATCH 64 fills, 120 balance changes, 6 cash levels, 6 scales and 9 paired effects")
