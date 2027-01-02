"""Последняя продажа, покрытие обязательств и рост относительно другого счета"""

from decimal import Decimal as D, localcontext
from pathlib import Path
import sys, argparse, csv, io, json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r213 import feed
from r213.feed import bounds, require
from r213.results.astra.api import study as frontier
from r213.results.sol_1.api import study as limits
from r213.results.sol_2.api import study as balances
from r213.results.sol_3.api import study as availability
from r213.results.sol_4.api import study as prices
from r213.acceptance import app, report


def matches(xs, b):
    require(
        all(abs(a - z) <= D("1e-8") for a, z in zip(xs, bounds(b), strict=True)),
        "несогласованные границы",
    )


def logarithms(left, right, n):
    return tuple((x / y).ln() * feed.BP / n for x, y in zip(left, reversed(right)))


def leg(c, key, rate, slip, t, u):
    q = feed.close(c, key, rate, slip)
    require(u["book"] == c[key]["book"] and u["status"] == "OK", "книга")
    for k in (
        "cash_usd",
        "due_usd",
        "after_usd",
        "loss_usd",
        "fee_usd",
        "stocks_usd",
        "sale_usd",
    ):
        matches(q[k], t[k])
    for k in ("cash_usd", "due_usd", "total_usd"):
        matches(q["after_usd" if k == "total_usd" else k], u[k])
    result = dict(
        c[key],
        **t,
        withdrawals=u["withdrawals"],
        nav_usd=c["levels"][str(rate)][key + "_usd"],
    )
    for pct in feed.WITHDRAWALS:
        r = result["withdrawals"][str(pct)]
        for portion, k in ((0, "short_before_usd"), (100, "short_after_usd")):
            x = app.available(result, rate, slip, portion, pct)
            matches(bounds(x["short_usd"]), r[k])
        share = r["required_fraction"]
        if x["status"] == "IMPOSSIBLE":
            require(share is None and r["status"] == "IMPOSSIBLE", "невозможный вывод")
        else:
            need = max(D(0), D(pct) / 100 - 1 + q["weight"])
            ratio = need * q["nav_usd"][0] / q["due_usd"][0] if need else D(0)
            require(
                share is not None and abs(D(share) - ratio) < D("1e-14"), "порог вывода"
            )
    return result


def combine(c, rate, slip, parts):
    a, s, t, u, w = parts
    require(s["status"] == w["status"] == "OK", "ограничения")
    legs = {key: leg(c, key, rate, slip, t[key], u[key]) for key in ("left", "right")}
    left, right = (bounds(t[k]["after_usd"]) for k in ("left", "right"))
    gap = feed.delta(left, right)
    matches(gap, t["difference_usd"])
    matches(gap, w["common_usd"])
    mean = logarithms(left, right, c["months"])
    matches(mean, a["mean_bp"])
    matches(mean, w["common_bp"])
    matches([((v * 12 / feed.BP).exp() - 1) * 100 for v in mean], a["year_pct"])
    left_max, right_max = (
        feed.close(c, k, rate, 0)["after_usd"][1] for k in ("left", "right")
    )
    independent = ((left[0], left_max), (right[0], right_max))
    matches(feed.delta(*independent), w["independent_usd"])
    matches(logarithms(*independent, c["months"]), w["independent_bp"])
    if c["id"] == "STRICT/H-M" and rate == 10 and slip == 0:
        require(
            0 < mean[0] <= mean[1] < feed.DELTA
            and a["decision"] == "PASS"
            and s["turn_status"] == s["dd_status"] == "PASS",
            "критерий H-M",
        )
    return dict(
        period=c["period"],
        pair=c["pair"],
        months=c["months"],
        end=c["end"],
        fee_bp=rate,
        slip_bp=slip,
        **legs,
        **a,
        **{k: s[k] for k in ("turnover_pp", "drawdown_pp", "turn_status", "dd_status")},
        difference_usd=t["difference_usd"],
        change_usd=t["change_usd"],
        independent_usd=w["independent_usd"],
        independent_bp=w["independent_bp"],
        settlement_date="UNKNOWN",
        adaptive_var="UNKNOWN",
        statistical="UNKNOWN",
    )


def flat(r):
    row = {k: v for k, v in r.items() if not isinstance(v, dict)}
    for side in ("left", "right"):
        for name in ("cash_usd", "fee_usd", "loss_usd", "due_usd", "after_usd"):
            for end, v in r[side][name].items():
                row[f"{side}_{name}_{end}"] = v
        row[side + "_receipt_fraction_for_80pct"] = r[side]["withdrawals"]["80"][
            "required_fraction"
        ]
    for k in (
        "difference_usd",
        "change_usd",
        "mean_bp",
        "year_pct",
        "turnover_pp",
        "drawdown_pp",
        "independent_usd",
        "independent_bp",
    ):
        for end, v in r[k].items():
            row[f"{k}_{end}"] = v
    return row


def build():
    studies = [f() for f in (frontier, limits, balances, availability, prices)]
    rows = []
    with localcontext() as ctx:
        ctx.prec = 55
        for c in feed.cases():
            items = [z["cases"][c["id"]] for z in studies]
            require(all(part["status"] == "OK" for part in items), "статус работ")
            require(
                items[3]["settlement_timing_status"] == "UNKNOWN"
                and items[3]["settlement_date"] is None,
                "срок поступления",
            )
            for rate in feed.RATES:
                for slip in feed.SLIPS:
                    parts = [v["levels"][str(rate)][str(slip)] for v in items]
                    rows.append(combine(c, rate, slip, parts))
    require(len(rows) == 252, "покрытие")
    example = app.choose(rows, "H-M", 10, 0, False, 0, 80)
    data = dict(rows=rows, panels=[x["panel"] for x in studies])
    return {
        "summary.csv": csv_bytes([flat(r) for r in rows]),
        "data.json": (
            json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode(),
        "example.txt": (app.describe(example) + "\n").encode(),
        "figure.svg": report.chart(example).encode(),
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
            "MATCH R213",
            len(files),
            "files, 252 exit scenarios",
        )
