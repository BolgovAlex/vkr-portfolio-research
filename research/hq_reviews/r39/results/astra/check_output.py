"""Авторская сверка CSV по матрицам R25 через fsum и log1p"""
import csv
from math import fsum, log1p
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r39.results.astra.source import HQ, METHODS, MODES, SIGNAL, prior, require


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def check(folder):
    full, summaries, scenarios, omissions = (read(folder/(name+".csv"))
        for name in ("comparison", "summary", "scenarios", "leave_one_out"))
    require((len(full),len(summaries),len(scenarios),len(omissions)) == (2,4,240,32), "output sizes")
    for mode in MODES:
        tables = {}
        for model,method in METHODS.items():
            path = HQ / "r25/results/astra/matrices" / f"{SIGNAL}_{method}_{mode}.csv"
            prior.read(path)
            tables[model] = read(prior.ROOT/path)
        ids = set(tables["H"][0]) & set(tables["B"][0])
        require(len(ids) == 16, "control intersection")
        weight = 0.8 / (16*(1+0.8*0.0003))

        def evaluate(model, withheld=None):
            order = sorted(ids-{withheld}, reverse=model=="B")
            returns = [fsum(weight*(float(row[sid])-0.0003) for sid in order) for row in tables[model]]
            logs = [log1p(v) for v in returns]
            return returns, fsum(logs if model=="H" else reversed(logs))/60

        def gap(withheld=None):
            return 10000*(evaluate("B",withheld)[1]-evaluate("H",withheld)[1])

        for model in METHODS:
            values, mean = evaluate(model)
            row, = [v for v in summaries if (v["model"],v["interpolation"]) == (model,mode)]
            require(abs(float(row["mean_ln"])-mean) < 1e-16 and abs(1+min(values)-float(row["minimum"])) < 3e-16
                    and int(row["below_one"]) == sum(x < 0 for x in values), "summary")
            rows = [v for v in scenarios if (v["model"],v["interpolation"]) == (model,mode)]
            require(len(rows) == len(values) == 60 and all(int(v["local_scenario"]) == i
                    and abs(1+values[i-1]-float(v["multiplier"])) < 3e-16 for i,v in enumerate(rows,1)), "gross")
        base = gap()
        row, = [v for v in full if v["interpolation"] == mode]
        require(abs(float(row["b_minus_h_bp"])-base) < 1e-12, "gap")
        delta = {sid:gap(sid)-base for sid in ids}
        rows = [v for v in omissions if v["interpolation"] == mode]
        require(len(rows) == len({v["security_id"] for v in rows}) == 16, "omission keys")
        for i,sid in enumerate(sorted(ids,key=lambda k:-abs(delta[k])),1):
            v = rows[i-1]
            require(int(v["rank_abs_change"]) == i and v["security_id"] == sid
                    and abs(float(v["change_bp"])-delta[sid]) < 1e-12
                    and abs(float(v["b_minus_h_bp"])-base-delta[sid]) < 1e-12, "omission")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
    print("PASS 240 multipliers, 32 omissions")
