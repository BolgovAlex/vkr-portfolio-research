"""R207. Полный объем, денежный недобор и бюджет исходного заказа"""

import argparse, csv, io, sys
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r207 import feed
from r207.feed import require
from r207.acceptance import app
from r207.acceptance.figure import chart
from r207.results.sol_4.api import depth


def evaluate(c, mark):
    p = {k: v for k, v in c.items() if k != "arrivals"}
    result = app.arrival(p, c["arrivals"])
    t, u, k = result["order"], result["cash"], result["capacity"]
    w = depth(c)
    require(
        all(t[key] == v for key, v in w.items() if key in t and key != "delays"),
        "границы по исходной цели",
    )
    a = app.loss(c, mark)
    require((mark is None) == (a["safe_status"] == "NO_NEXT"), "срок")
    fields = "id signal_id mode symbol side shares mid2 nominal2 p0 safe base lo hi visible_hi status base_status short_lo2 short_hi2 base_short2"
    row = {key: t[key] for key in fields.split()}
    row.update({key: k[key] for key in ("sure", "possible", "censored")})
    row.update(
        {
            key: u[key]
            for key in (
                "reserve",
                "cash_cut",
                "affordable",
                "reserve_breach",
                "cash_limit",
                "funded_reserve",
                "sale_receivable",
            )
        }
    )
    row.update(
        funded_lo=u["lo"],
        funded_hi=u["hi"],
        funded_status=u["status"],
        loss=a["safe_status"],
        base_loss=a["base_status"],
    )
    return row


def compare(bounds):
    low, high = bounds["AMZN"]
    other = [bounds[s] for s in ("INTC", "MSFT")]
    if all(low > x[1] for x in other):
        return "PASS"
    if any(high <= x[0] for x in other):
        return "FAIL"
    return "UNKNOWN"


def summarize(tasks):
    result = []
    for mode in feed.MODES:
        bounds = {}
        rows = []
        for symbol in feed.SYMBOLS:
            group = [x for x in tasks if (x["mode"], x["symbol"]) == (mode, symbol)]
            require(len({x["signal_id"] for x in group}) == len(group) == 24, "группа")

            def total(key):
                return sum(x[key] for x in group)

            def count(key, value):
                return sum(x[key] == value for x in group)

            v = total("nominal2")
            lo, hi = total("short_lo2"), total("short_hi2")
            bounds[symbol] = (F(lo, v), F(hi, v))
            r = dict(
                mode=mode,
                symbol=symbol,
                nominal2=v,
                short_lo2=lo,
                short_hi2=hi,
                low_pct=f"{100 * lo / v:.2f}",
                high_pct=f"{100 * hi / v:.2f}",
                base_short2=total("base_short2"),
                cash_short2=sum(x["cash_cut"] * x["mid2"] for x in group),
                cash_cuts=sum(x["cash_cut"] > 0 for x in group),
                censored=total("censored"),
            )
            for key in ("status", "base_status", "funded_status", "loss", "base_loss"):
                for value in (
                    ("PASS", "FAIL", "UNKNOWN", "NO_NEXT")
                    if key.endswith("loss")
                    else ("PASS", "FAIL", "UNKNOWN")
                ):
                    r[key + "_" + value] = count(key, value)
            rows.append(r)
        status = compare(bounds)
        for row in rows:
            row["amzn_leads"] = status
        result.extend(rows)
    return result


def build():
    marks = feed.marks()
    tasks = [evaluate(c, marks[c["signal_id"]]) for c in feed.cases()]
    require(len({x["id"] for x in tasks}) == len(tasks) == 360, "задачи")
    summary = summarize(tasks)
    status = [
        x["amzn_leads"]
        for x in summary
        if x["mode"] in ("Q2000", "USD100000") and x["symbol"] == "AMZN"
    ]
    conclusion = (
        "FAIL"
        if "FAIL" in status
        else "PASS"
        if status == ["PASS", "PASS"]
        else "UNKNOWN"
    )
    example = "\n\n".join(
        app.display(app.resolve("AMZN-36000-BUY/" + m, "report"))
        for m in ("USD10000", "USD100000")
    )
    return {
        "tasks.csv": csv_bytes(tasks),
        "summary.csv": csv_bytes(summary),
        "example.txt": (example + "\n").encode(),
        "depth.svg": chart(summary).encode(),
        "hypothesis.txt": (conclusion + "\n").encode(),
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
        print("MATCH R207", len(files), "files, 360 tasks, 1080 arrivals")
