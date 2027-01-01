"""Единая проверка вклада прогноза и следующего решения"""

from pathlib import Path
from math import log, isfinite
import sys
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r173 import feed
from r173.feed import require
from r173.results.astra.api import decompose
from r173.results.sol_1.api import accuracy
from r173.results.sol_2.api import actions
from r173.results.sol_3.api import tail
from r173.results.sol_4.api import slippage

ROLES = dict(astra=decompose, sol_1=accuracy, sol_2=actions, sol_3=tail, sol_4=slippage)


def calendar(rows):
    past = []
    for r in rows:
        day = r["day"]
        end = r["end"]
        require(day < end and (not past or past[-1] <= day), "Порядок")
        n = sum(t < day for t in past)
        require(
            n == r["n"] and (r["fit"] is not None) == (r["ready"] and n >= 24),
            "Прогрев",
        )
        if r["ready"]:
            past.append(end)
        if r["fit"] is None:
            continue
        p = r["pair"]
        require(
            all(g is not None and g > 0 for g in p["g"])
            and p["d"] is not None
            and isfinite(p["d"]),
            "UNKNOWN - исход",
        )
        require(
            abs(log(float(p["g"][0])) - log(float(p["g"][1])) - p["d"]) < 1e-14,
            "Логарифм",
        )
        a = p["amount"]
        require(
            a >= 0 and p["fee"] == a / 1000 and p["cash"] == 1 - a - p["fee"] >= 0,
            "Деньги",
        )
        for nom in p["v"]:
            require(
                sum(nom) == a
                and min(nom) >= 0
                and 10 * max(nom) <= 1 - p["fee"]
                and 5 * a <= 4 * (1 - p["fee"]),
                "Лимиты",
            )
        for model in ("CAL_H", "CAL_HB"):
            require(
                r["choices"][model]
                == ("B" if r["fit"]["pred"][model] > 1e-10 else "H"),
                "Смена",
            )
        require(r["choices"]["H"] == "H", "Постоянный выбор")


def decision(stats, practical):
    if any(s is None or min(s["support"]) < 5 for s in stats):
        return "UNKNOWN"
    ok = all(s["low"] > 0 and (not practical or s["mean"] >= feed.DELTA) for s in stats)
    return "PASS" if ok else "UNCONFIRMED"


def confirm(rows, main, practical):
    intervals = []
    for c in feed.DECISIONS if practical else feed.CONTROLS:
        x = []
        for r in rows:
            if r["fit"] is None:
                x.append(None)
                continue
            if practical:
                logs = dict(
                    zip("BH", map(lambda g: log(float(g)), r["pair"]["g"]), strict=True)
                )
                use = r["choices"]
                x.append(logs[use["CAL_HB"]] - logs[use[c]])
            else:
                y = r["pair"]["d"]
                pred = r["fit"]["pred"]
                x.append(
                    (pred["CAL_HB"] - pred[c]) * (2 * y - pred[c] - pred["CAL_HB"])
                )
        saved = main["controls"][c]["net"] if practical else main["gains"][c]["12"]
        if saved is None:
            intervals.append(None)
            continue
        s = feed.interval(x)
        factor = 10000 if practical else 10**8
        require(
            min(s["support"]) >= 5
            and all(
                abs(factor * s[k] - saved[k]) < 1.1e-6 for k in ("mean", "low", "high")
            ),
            "Парная оценка",
        )
        intervals.append(s)
    require(decision(intervals, practical) == main["verdict"], "Критерий")


def report(parts):
    a, b, c, d, e = parts
    change = b["gains"]["CAL_H"]["12"]
    if a["gain"] is not None and change is not None:
        require(
            a["gain"] == change["mean"]
            and abs(a["cross"] - a["penalty"] - a["gain"]) < 2e-6,
            "Разложение",
        )
    require(
        d["balance_ok"] == a["evaluated"]
        and not any(p["over_budget"] for p in d["portfolios"].values()),
        "Касса и риск",
    )
    for k in feed.DECISIONS:
        net = c["controls"][k]["net"]
        for bound in e["controls"][k].values():
            require(bound["funded"] == a["evaluated"], "Обеспечение")
            if (
                net is not None
                and bound["lower"] is not None
                and bound["upper"] is not None
            ):
                require(bound["lower"] <= net["mean"] <= bound["upper"], "Наценка")
    return dict(
        months=a["months"],
        active=a["active"],
        evaluated=a["evaluated"],
        picks_b=a["picks_b"],
        accuracy=b["verdict"],
        actions=c["verdict"],
        mse_gain={k: b["gains"][k]["12"] for k in feed.CONTROLS},
        net={k: c["controls"][k]["net"] for k in feed.DECISIONS},
        hits={k: p["hits"] for k, p in d["portfolios"].items()},
    )


def calculate(root):
    rows = feed.panel(root)
    calendar(rows)
    counts = feed.counts(rows)
    parts = []
    for name, fn in ROLES.items():
        part = fn(rows)
        expected = json.loads(
            (HERE.parent / "results" / name / "output/summary.json").read_text()
        )["result"]
        require(expected == part and counts.items() <= part.items(), "Совместимость")
        parts.append(part)
    confirm(rows, parts[1], False)
    confirm(rows, parts[2], True)
    return report(parts)


if __name__ == "__main__":
    try:
        print(
            json.dumps(
                calculate(Path(sys.argv[1])), indent=2, sort_keys=True, allow_nan=False
            )
        )
    except Exception as exc:
        if str(exc).startswith("UNKNOWN"):
            raise SystemExit("UNKNOWN - нет обязательного исхода") from None
        raise SystemExit("STOP - совместный расчет не подтвержден") from None
