"""Границы капитала, роста и ограничений на длинной истории США"""

import argparse, csv, io, json, sys
from pathlib import Path
from decimal import Decimal as D, ROUND_FLOOR, ROUND_CEILING, localcontext

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r212 import feed
from r212.feed import require
from r212.results.astra.api import study as assess
from r212.results.sol_1.api import study as threshold
from r212.results.sol_2.api import study as balances
from r212.results.sol_3.api import study as limits
from r212.results.sol_4.api import study as pricing
from r212.acceptance import app, report


def ends(b):
    lo, hi = D(b["low"]), D(b["high"])
    require(lo <= hi, "порядок границ")
    return lo, hi


def delta(left, right):
    return left[0] - right[1], left[1] - right[0]


def relative(left, right, months):
    require(left[0] > 0 and right[0] > 0 and months > 0, "область логарифма")
    return tuple((x / y).ln() * feed.BP / months for x, y in zip(left, reversed(right)))


def intersect(*bounds):
    lo = max(x[0] for x in bounds)
    hi = min(x[1] for x in bounds)
    require(lo <= hi, "несовместимые границы")
    return lo, hi


def same(a, b):
    require(
        all(abs(x - y) < D("1e-14") for x, y in zip(a, b, strict=True)),
        "расхождение сводок",
    )


def point(lo, hi):
    if lo > feed.DELTA:
        return "ABOVE"
    if hi < 0:
        return "NEGATIVE"
    if lo == feed.DELTA:
        return "AT_LEAST"
    if hi == 0:
        return "NONPOSITIVE"
    if lo > 0 and hi < feed.DELTA:
        return "BELOW"
    return "UNKNOWN"


def put(r, k, x, n=8):
    for suffix, v, how in zip(("low", "high"), x, (ROUND_FLOOR, ROUND_CEILING)):
        r[k + "_" + suffix] = str(v.quantize(D(1).scaleb(-n), rounding=how))


def combine(c, rate, results):
    a, s, t, u, w = results
    n = c["months"]
    require(
        s["status"] == t["status"] == "OK" and w["status"] == "PASS", "статус входов"
    )
    require(
        u["var_status"] == "UNKNOWN" and (rate == 3 or s["statistical"] == "UNKNOWN"),
        "перенос статистики",
    )
    row = dict(
        period=c["period"],
        end=c["end"],
        months=n,
        ready=c["ready"],
        pair=c["pair"],
        fee_bp=rate,
    )
    books = []
    for side in ("left", "right"):
        key = side + "_nav"
        raw = ends(t[key])
        same(raw, ends(w[side + "_band"]))
        alt = ends(w[key])
        # Не приписываем архиву точность сверх сохраненной арифметики
        arch = alt[0] * (1 - feed.PAD), alt[1] * (1 + feed.PAD)
        nav = intersect(raw, ends(a[key]), arch)
        books.append(nav)
        put(row, side + "_usd", nav)
    broad = ends(s["mean_bp"])
    same(ends(s["capital_gap_usd"]), ends(t["delta_usd"]))
    same(ends(t["delta_usd"]), delta(ends(t["left_nav"]), ends(t["right_nav"])))
    same(broad, relative(ends(t["left_nav"]), ends(t["right_nav"]), n))
    same(ends(a["mean_bp"]), relative(ends(a["left_nav"]), ends(a["right_nav"]), n))
    mean = relative(*books, n)
    require(
        broad[0] - D("1e-14") <= mean[0] <= mean[1] <= broad[1] + D("1e-14"),
        "границы роста",
    )
    put(row, "difference_usd", delta(*books))
    put(row, "turnover_only_mean_bp", broad)
    put(row, "mean_bp", mean)
    put(row, "year_pct", tuple(100 * ((v * 12 / feed.BP).exp() - 1) for v in mean))
    put(row, "turnover_pp", ends(u["turnover_pp"]))
    put(row, "drawdown_pp", ends(u["drawdown_pp"]))
    row.update(
        growth=point(*mean),
        turnover=u["turn_status"],
        drawdown=u["dd_status"],
        statistical=s["statistical"],
        adaptive_var=u["var_status"],
    )
    if c["id"] == "STRICT/H-M" and rate == 10:
        require(
            point(*mean) == point(*broad) == "BELOW" and a["decision"] == "PASS",
            "основная гипотеза",
        )
    return row


def build():
    studies = [f() for f in (assess, threshold, balances, limits, pricing)]
    cases = feed.cases()
    ids = {c["id"] for c in cases}
    require(
        len(cases) == len(ids) == 6 and all(set(x["cases"]) == ids for x in studies),
        "сравнения",
    )
    books = {}
    rows = []
    with localcontext() as ctx:
        ctx.prec = 55
        for c in cases:
            parts = [x["cases"][c["id"]] for x in studies]
            for rate in feed.RATES:
                r = combine(c, rate, [x["levels"][str(rate)] for x in parts])
                for side in ("left", "right"):
                    k = c["period"], c[side]["book"], rate
                    pair = r[side + "_usd_low"], r[side + "_usd_high"]
                    require(
                        books.setdefault(k, pair) == pair, "капитал по разным парам"
                    )
                rows.append(r)
    require(len(books) == 48, "покрытие счетов")
    data = dict(
        rows=rows,
        panels=[x["panel"] for x in studies],
        base_intervals={k: x["blocks"] for k, x in studies[1]["cases"].items()},
    )
    return {
        "summary.csv": csv_bytes(rows),
        "data.json": (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode(),
        "example.txt": (app.describe(rows, "H-M", 10, False) + "\n").encode(),
        "figure.svg": report.chart(rows).encode(),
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
            "MATCH R212",
            len(files),
            "files, 36 fee cases",
        )
