"""Авторская сверка сохраненных таблиц через изменение стоимости в USD"""
from csv import DictReader
from fractions import Fraction as Q
import io
from itertools import product
import json
from math import fsum, log1p
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inputs import HQ, METHODS, MODES, R38, R39, SIGNAL, Snapshot, digest, require, rows, unique


def check(root, out):
    source = Snapshot(root)
    result = json.loads((out/"result.json").read_bytes())
    require(result["status"] == "PASS" and result["submission"] == "STOP"
            and result["actual_execution"] == result["ml_benefit"] == "UNKNOWN", "scope")
    for name, pin in result["output_sha256"].items():
        require(digest((out/name).read_bytes()) == pin, name)

    def index(table, *keys):
        return unique(rows((out/(table+".csv")).read_bytes()), *keys)

    base = R38/"results/sol_1/output"
    states = unique([r for r in source.csv(base/"scenarios.csv") if r["case"] == "BEFORE"], "model")
    issues = unique([r for r in source.csv(base/"issues.csv") if r["case"] == "BEFORE"],
                    "model", "security_id")
    orders = unique(source.csv(R39/"inputs/decision.csv"), "model", "security_id")
    saved = index("weights", "portfolio", "security_id")
    require(orders.keys() == issues.keys() == saved.keys() and len(orders) == 59, "weights")
    exposure = {p: {} for p in "HBM"}
    costs = dict.fromkeys("HBM", Q(0))
    for k, trade in orders.items():
        p, sid = k
        size = int(trade["cash_limited_signed"])
        start, price = int(issues[k]["shares"]), Q(issues[k]["mark_usd"])
        costs[p] += abs(size)*price*Q("0.0003")
        require(int(saved[k]["final_shares"]) == start+size, "shares")
        if start+size:
            exposure[p][sid] = (start+size)*price
    nav = {p: Q(states[p,]["nav_usd"]) for p in "HBM"}
    for (p, sid), row in saved.items():
        require(Q(row["weight_exact"])*(nav[p]-costs[p]) == exposure[p].get(sid, 0), "weight")

    fields = ("interpolation", "forecast", "portfolio")
    cross = index("cross", *fields)
    scenario = index("scenarios", *fields, "scenario")
    coverage = index("coverage", *fields)
    require(len(scenario) == 720 and len(cross) == len(coverage) == 12, "combinations")
    pairs = index("pairs", "interpolation", "forecast", "from_portfolio", "to_portfolio")
    shift = index("forecast_changes", "interpolation", "portfolio")
    paths = index("decomposition", "interpolation", "order")
    require((len(pairs), len(shift), len(paths)) == (12, 6, 6), "comparisons")
    errors = []

    def compare(value, stored):
        errors.append(abs(value - float(stored)))
        require(errors[-1] < 1e-12, "log bp")

    for mode in MODES:
        score = {}
        for f, method in METHODS.items():
            raw = source.read(HQ/f"r25/results/astra/matrices/{SIGNAL}_{method}_{mode}.csv")
            matrix = list(DictReader(io.StringIO(raw.decode())))
            require(len(matrix) == 60, "row count")
            for p in "HBM":
                k = mode, f, p
                require(coverage[k]["active"] == coverage[k]["matched"] == "16", "universe")
                returns = []
                for i, row in enumerate(matrix, 1):
                    pnl = sum(usd * Q(float(row[sid])) for sid, usd in exposure[p].items())
                    r = (pnl - costs[p]) / nav[p]
                    obs = scenario[*k, str(i)]
                    require(abs(1+r-Q(obs["multiplier"])) <= Q(1, 2*10**36)
                            and int(obs["below_one"]) == (r < 0), "multiplier")
                    returns.append(r)
                require(sum(r < 0 for r in returns) == int(cross[k]["below_one"]), "below one")
                score[f, p] = fsum(log1p(float(r)) for r in returns)*10000/60
                compare(score[f, p], cross[k]["expected_log_bp"])
        for f, (x, y) in product("HB", ("HB", "HM", "BM")):
            compare(score[f, y]-score[f, x], pairs[mode, f, x, y]["difference_bp"])
        for p in "HBM":
            compare(score["B", p]-score["H", p], shift[mode, p]["B_minus_H_bp"])
        total = score["B", "B"]-score["H", "H"]
        first = score["B", "H"]-score["H", "H"]
        second = score["B", "B"]-score["H", "B"]
        for order, forecast in zip(("forecast_first", "portfolio_first", "average"),
                                   (first, second, (first+second)/2), strict=True):
            line = paths[mode, order]
            compare(forecast, line["forecast_bp"])
            compare(total-forecast, line["portfolio_bp"])
            compare(total, line["total_bp"])
            require(line["check"] == "PASS" and line["residual_bp"] == "0", "identity")
    print(f"PASS weights={len(saved)} multipliers={len(scenario)} checks_bp={len(errors)} "
          f"max_error_bp={max(errors):.3g}")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
