"""Сверка денежных границ и сборка автономного отчета R210"""

import argparse, csv, io, json, sys
from pathlib import Path
from fractions import Fraction

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r210 import feed
from r210.feed import require
from r210.results.astra.api import study as thresholds
from r210.results.sol_1.api import study as cuts
from r210.results.sol_2.api import study as test_account
from r210.results.sol_3.api import study as payments
from r210.results.sol_4.api import study as exchange
from r210.acceptance import app, report


def coverage(packet, level, case):
    orders = packet["buys"]
    per = {k: feed.reserve_per_share(v) for k, v in orders.items()}
    amounts = sorted((p, n) for k, p in per.items() if (n := orders[k]["sent"]))
    quantities = case["quantities"]
    require(
        all(k in orders and 0 < v <= orders[k]["sent"] for k, v in quantities.items()),
        "объем покупки",
    )
    deficit = packet["stress"][str(level)]["deficit"]
    value = sum(per[k] * v for k, v in quantities.items())
    n = sum(quantities.values())
    require(case["deficit"] == deficit and case["released"] == value, "сумма резерва")
    require(case["max_one"] == max(per.values(), default=None), "одна акция")
    if value < deficit:
        require(
            case["status"] == "INSUFFICIENT"
            and case["minimum"] is None
            and value == packet["reserve"],
            "всю покупку снять недостаточно",
        )
    else:
        require(
            case["status"] == ("CUT" if deficit else "OK") and case["minimum"] == n,
            "количество",
        )
        if n:
            left = n - 1
            ceiling = 0
            for price, count in reversed(amounts):
                take = min(left, count)
                ceiling += take * price
                left -= take
            require(ceiling < deficit, "можно снять меньше")
    return dict(
        book=packet["book"],
        signal=packet["signal"],
        execution=packet["execution"],
        settled=packet["settled"],
        bp=level,
        cash=packet["cash"],
        reserve=packet["reserve"],
        rights=packet["rights"],
        original=packet["slack"],
        **packet["stress"][str(level)],
        status=case["status"],
        max_one=case["max_one"],
        minimum=case["minimum"],
        released=value,
        witness=" ".join(k + " x " + str(v) for k, v in sorted(quantities.items())),
    )


def build():
    A, S, T, U, W = thresholds(), cuts(), test_account(), payments(), exchange()
    packets = feed.packets()
    require(len({x["id"] for x in packets}) == len(packets) == 36, "сигналы")
    rows = []
    for p in packets:
        key = p["id"]
        money = U["cases"][key]
        require(
            all(
                p[k] == money[k]
                for k in (
                    "cash",
                    "reserve",
                    "rights",
                    "slack",
                    "settled",
                    "sale_net",
                    "end_cash",
                )
            )
            and money["stress10"] == p["stress"]["10"],
            key,
        )
        for level in feed.LEVELS:
            row = coverage(p, level, S["cases"][key + "/" + str(level)])
            require(
                row["cash"] - row["reserve"] - row["buy"] - row["sale"]
                == row["remaining"]
                and row["deficit"] == max(0, -row["remaining"]),
                key,
            )
            rows.append(row)
    summary = []
    for b in feed.BOOKS:
        for l in feed.LEVELS:
            group = [r for r in rows if r["book"] == b and r["bp"] == l]
            require(len(group) == 12, b)
            worst = min(group, key=lambda r: r["remaining"])
            summary.append(
                dict(
                    book=b,
                    bp=l,
                    signals=len(group),
                    short=sum(r["deficit"] > 0 for r in group),
                    single=sum(r["minimum"] == 1 for r in group),
                    multiple=sum((r["minimum"] or 0) > 1 for r in group),
                    insufficient=sum(r["minimum"] is None for r in group),
                    required=worst["deficit"],
                    critical=worst["signal"],
                    min_slack=worst["remaining"],
                )
            )
    comparisons = []
    for pair in feed.PAIRS:
        base = feed.comparison(pair)
        for l, r in base["levels"].items():
            low, high = int(r["low"]), int(r["high"])
            amount = max(
                g["required"]
                for g in summary
                if g["bp"] == l and g["book"] in pair.split("-")
            )
            for extra in feed.BUFFERS:
                tested = A["cases"][pair + "/" + str(extra)]
                state = tested["levels"][str(l)]
                cash = extra * feed.START // 10000
                positive = low > 0 if base["delta"] > 0 else high < 0
                require(
                    state["sign"] == positive
                    and state["funded"] == (amount <= cash)
                    and state["both"] == (positive and amount <= cash),
                    "пара " + pair,
                )
                require(
                    (l < Fraction(tested["threshold_bp"])) == state["both"],
                    "первая потеря гарантии",
                )
                comparisons.append(
                    dict(
                        pair=pair,
                        bp=l,
                        buffer_bp=extra,
                        delta=base["delta"],
                        low=low,
                        high=high,
                        required=amount,
                        **state,
                    )
                )
    require(len(T["cases"]) == 18 and W["summary"]["R186"]["variants"] == 2592, "охват")
    panels = [part["panel"] for part in (S, U, A, T, W)]
    for p in panels:
        require(
            p["answer"]
            and p["note"]
            and all(len(r) == len(p["columns"]) for r in p["rows"]),
            "подписи",
        )
    data = dict(summary=summary, rows=rows, pairs=comparisons, panels=panels)
    return {
        "summary.csv": csv_bytes(summary),
        "packets.csv": csv_bytes(rows),
        "pairs.csv": csv_bytes(comparisons),
        "data.json": (
            json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode(),
        "report.html": report.render(data, "B", 10, 0).encode(),
        "example.txt": app.message(app.select(data, "B", 10, 0)).encode(),
    }


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    target = parser.parse_args().out
    files = build()
    if target:
        target.mkdir()
    for name, value in files.items():
        if target:
            (target / name).write_bytes(value)
        else:
            require((HERE / "output" / name).read_bytes() == value, name)
    if not target:
        print(
            "MATCH R210",
            len(files),
            "files, 36 packets x 9 levels, 18 TEST, 2592 market cases",
        )
