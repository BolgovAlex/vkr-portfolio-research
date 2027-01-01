"""R205. Совместимость наблюдаемых цен и гарантии на счет"""

import argparse, csv, io, sys
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r205 import feed
from r205.feed import require
from r205.acceptance import app
from r205.acceptance.figure import chart
from r205.results.astra.api import coverage
from r205.results.sol_1.api import risk
from r205.results.sol_2.api import report
from r205.results.sol_4.api import ticks, diagnostic


def reconcile(p, r, plan, limits):
    c = feed.combine(p, r)
    ct = coverage(c, 100)
    z = report(p, r, 100)
    diag = diagnostic(c, 100)
    for k in ("fills", "rejected", "weight", "compatible", "share"):
        require(ct[k] == z[k], p["id"] + " " + k)
    require(
        z["reserve"] == plan["reserve"] and z["released"] == plan["released"], "резерв"
    )
    no_fee = nearest = 0
    for name, x in z["orders"].items():
        y = diag["orders"][name]
        require(
            x["bound"]
            == plan["orders"][name]["bound"]
            == limits["orders"][name]["bound"],
            "предел",
        )
        require(x["status"] == y["compatibility"]["bound"], "статус")
        if x["q"]:
            require(x["cost"] == y["cost_micros"], "затраты")
            require((x["status"] == "WITHIN") == (F(x["rate_bp"]) <= 100), "ставка")
            no_fee += int(y["compatibility"]["no_fee"] != x["status"])
            nearest += int(y["compatibility"]["nearest"] != x["status"])
    return dict(
        id=p["id"],
        book=p["book"],
        signal=p["signal"],
        execution=r["execution"],
        phase=z["phase"],
        start=p["start"],
        original=p["reserve"],
        released=plan["released"],
        slack=plan["slack"],
        original_slack=p["slack"],
        **plan["risk"],
        weight=z["weight"],
        compatible=z["compatible"],
        share=z["share"],
        fills=z["fills"],
        outside=z["outside"],
        rejected=z["rejected"],
        no_fee=no_fee,
        nearest=nearest,
    )


def threshold(group):
    items = sorted(
        (feed.rate(o, o["price"]), abs(o["q"]) * o["m"] * feed.CENT)
        for c in group
        for o in feed.lines(c)
        if o["q"]
    )
    total = sum(n for x, n in items)
    require(total > 0, "UNKNOWN оборот")
    sofar = 0
    for x, n in items:
        sofar += n
        if 20 * sofar >= 19 * total:
            return max(0, feed.ceiling(x.numerator, x.denominator))


def coverage_rows(group, limits, kind):
    rows = []
    for c in group:
        b = limits[c["id"]]
        t = coverage(c, b)
        rows.append(
            dict(
                id=c["id"],
                book=c["book"],
                variant=kind,
                b=b,
                weight=t["weight"],
                compatible=t["compatible"],
                within25=b <= c["cap"],
                execution=c["execution"],
            )
        )
    return rows


def summary(rows, model, kind):
    rs = [r for r in rows if r["book"] == model and r["variant"] == kind]
    wt = sum(r["weight"] for r in rs)
    num = sum(r["compatible"] for r in rs)
    return dict(
        book=model,
        variant=kind,
        covered=num,
        weight=wt,
        share=str(F(num, wt)) if wt else None,
        in_budget=sum(r["within25"] for r in rs),
        packages=len(rs),
        meets95=(20 * num >= 19 * wt) if wt else None,
    )


def build():
    ps = feed.plans()
    plans = {k: app.plan(p, 100) for k, p in ps.items()}
    limits = {k: ticks(p, 100) for k, p in ps.items()}
    caps = {k: v["risk"]["max_budget"] for k, v in plans.items()}
    safe = min(caps.values())
    rs = feed.replies()
    require(len(ps) == 36 and ps.keys() == rs.keys(), "решения")
    packets = [reconcile(p, rs[k], plans[k], limits[k]) for k, p in ps.items()]
    cases = [dict(feed.combine(p, rs[k]), cap=caps[k]) for k, p in ps.items()]
    required = {m: threshold([c for c in cases if c["book"] == m]) for m in feed.BOOKS}
    full = max(required.values())
    rows, results = [], []
    for b in [
        *sorted(
            set(feed.BUDGETS) | {safe, safe + 1, full - 1, full, *required.values()}
        ),
        None,
    ]:
        kind = "per_packet" if b is None else str(b)
        curr = coverage_rows(cases, caps if b is None else dict.fromkeys(ps, b), kind)
        rows.extend(curr)
        for m in feed.BOOKS:
            hit = summary(curr, m, kind)
            if b is not None:
                require(hit["meets95"] == (b >= required[m]), "граница оборота")
            results.append(hit)
    for r in packets:
        p = ps[r["id"]]
        b = r["max_budget"]
        require(
            risk(p, b)["meets_25"] and (b == 10000 or not risk(p, b + 1)["meets_25"]),
            "граница счета",
        )
    examples = (
        "\n\n".join(
            [app.text(app.budget("B/2020-06-30", b)) for b in (100, None)]
            + [app.text(app.budget("B/2020-04-30", 100, True), "CUSIP.278642103")]
        )
        + "\n"
    )
    return {
        "summary.csv": csv_bytes(results),
        "packets.csv": csv_bytes(packets),
        "frontier.csv": csv_bytes(rows),
        "example.txt": examples.encode(),
        "bounds.svg": chart(results, safe, full).encode(),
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
        print("MATCH R205", len(files), "files, 36 packets, 431 orders")
