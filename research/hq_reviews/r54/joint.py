"""Сверка денежных итогов, прав, риска и прогнозов первого интервала R53."""
import csv
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r53"
MODELS = "HBMI"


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


def scores():
    estimates = by("astra", "scores", "security_id forecast level")
    weights = by("astra", "weighted", "metric model")
    events = by("sol_3", "scores", "security_id case level")
    summary = by("sol_3", "score_summary", "case level")
    book = by("sol_4", "purchases", "model security_id")
    require(len(estimates) == 96 and len(book) == 30, "coverage")
    for (k, forecast, level), row in estimates.items():
        right = events[k, "EARNED", "Q" + level[-2:]]
        name = forecast.lower()
        require(F(row["quantile"]) == F(right["q_" + name]) and
                F(row["y"]) == F(right["observed"]) and
                F(row["loss"]) == F(right["loss_" + name]), k, forecast, level)
    for (m, k), row in book.items():
        for forecast in ("HIST", "ML"):
            median = estimates[k, forecast, "0.50"]
            require(F(row[forecast.lower() + "_q50"]) == F(median["quantile"]) and
                    F(row["observed_y"]) == F(median["y"]), m, k)
    require(F(summary["EARNED", "ALL"]["ml_minus_hist"]) ==
            F(weights["quantile", "I"]["gap"]), "equal weights")


def levels():
    values = {k: row for (k,), row in by("sol_2", "account", "model").items()}
    receipts = by("sol_3", "income", "model date")
    buying = by("sol_4", "cost", "model step_cents")
    portfolio = by("astra", "portfolio", "model method")
    for m in MODELS:
        row = values[m]
        for date, prefix in (("2020-01-31", "jan_"), ("2020-02-03", "")):
            r = receipts[m, date]
            require(F(r["earned_micro"]) == F(r["paid_micro"]) + F(r["open_micro"])
                    == F(row[prefix + "rights_micro"]), m, date)
        for method in ("once", "separate"):
            matched = portfolio[m, method]
            for f, source in (("fee", "fee"), ("equity", "entry"), ("result", "result"),
                              ("last", "last_result")):
                require(F(matched[f + "_micro"]) == F(row[source + "_micro"]), f, m, method)
        if m != "I":
            require(F(buying[m, "0"]["net_micro"]) == F(row["result_micro"]), m)
    return values


def differences(values):
    risk = by("sol_1", "active", "pair forecast rounding")
    sims = by("sol_1", "scenarios", "pair forecast rounding scenario_index0")
    bridges = by("sol_2", "forecast_bridge", "pair rounding")
    costs = by("sol_4", "independent_bounds", "pair")
    ranks = by("hq", "ranking", "pair forecast basis")
    require(len(sims) == 960 and len(risk) == 16, "scenarios")
    for (pair, forecast, method), row in risk.items():
        a, b = pair.split("-")
        gain = F(values[a]["result_micro"]) - F(values[b]["result_micro"])
        require(gain == F(row["actual_micro"]), pair)
        xs = [F(sims[pair, forecast, method, str(i)]["result_micro"]) for i in range(60)]
        mean = sum(xs) / 60
        require(mean == F(row["mean_micro"]) and
                sum((v - mean)**2 for v in xs) / 60 == F(row["variance_micro2"]),
                pair, forecast, method)
        if b == "I":
            continue
        bridge = bridges[pair, method]
        require(mean == F(bridge[forecast.lower() + "_micro"]), pair, method)
        require(gain == F(bridge["observed_micro"]) == F(costs[pair,]["base_net_micro"])
                == F(ranks[pair, forecast, "y"]["net_micro"]), pair, forecast)
        no_rights = gain - F(values[a]["rights_micro"]) + F(values[b]["rights_micro"])
        require(no_rights == F(ranks[pair, forecast, "p"]["net_micro"]), pair, "p")


if __name__ == "__main__":
    scores()
    differences(levels())
    print("MATCH 96 scores, 30 buys, 8 income rows, 4 accounts, 960 scenarios, 12 pair decompositions")
