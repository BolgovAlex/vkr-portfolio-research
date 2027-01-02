"""R209. Границы цены и денежный запас по сохраненным исполнениям"""

import argparse, csv, io, sys
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r209 import feed
from r209.feed import require
from r209.acceptance import app
from r209.acceptance.figure import chart
from r209.results.astra.api import frontier
from r209.results.sol_1.api import witness
from r209.results.sol_3.api import funding
from r209.results.sol_4.api import controls


def verify_witness(c, w):
    if w["status"] == "NO_CROSS":
        require(w["cap_margin_lower"] > 0 and not w["steps"], "недостижимость")
        return []
    require(
        w["status"] in ("EXACT", "BOUNDED") and F(w["lower_bp"]) <= F(w["upper_bp"]),
        "порог",
    )
    require(
        (w["status"] == "EXACT") == (w["lower_bp"] == w["upper_bp"]), "разрешимость"
    )
    rate = F(w["upper_bp"])
    check = app.audit(c, rate, w["steps"])
    require(check["margin"] == w["margin"] <= 0, "достижимость")
    for book, m in check["cash"].items():
        require(m["min_slack"] == w["min_slack"][book] >= 0, "обеспечение")
    rows = []
    for key, t in sorted(w["steps"].items()):
        g = c["groups"][key]
        rows.append(
            dict(
                id=c["id"],
                group=key,
                ticks=t,
                due=feed.due(g),
                p=g["p"],
                effective_bp=str(F(t * 10000, g["p"])),
                left_extra=g["qty"].get(c["left"], 0) * feed.unit(g) * t,
                right_extra=g["qty"].get(c["right"], 0) * feed.unit(g) * t,
                directed_loss=c["direction"] * feed.coefficient(c, g) * t,
            )
        )
    require(max(F(r["effective_bp"]) for r in rows) == rate, "ставка примера")
    return rows


def build():
    data = feed.load()
    cash = {b: funding(data, b) for b in feed.BOOKS}
    files = {}
    summary = []
    levels = []
    steps = []
    for c in feed.cases():
        a = frontier(c)
        w = witness(c)
        ctl = controls(c)
        require(
            a["threshold_bp"]
            == ctl["shared"]["threshold_bp"]
            == w["price_only"]["threshold_bp"],
            "единый порог",
        )
        require(a["margin_before"] > 0 >= a["margin_at"], "первое касание")
        example = verify_witness(c, w)
        steps.extend(example)
        l, r = c["left"], c["right"]
        last = c["signals"][l][-1]["signal"]
        after = (
            sum(row["directed_loss"] for row in example if row["due"] > last)
            if example
            else None
        )
        row = dict(
            id=c["id"],
            delta=c["delta"],
            price_bp=a["threshold_bp"],
            before=a["margin_before"],
            at=a["margin_at"],
            independent_bp=ctl["independent"]["threshold_bp"],
            uniform_bp=ctl["uniform"]["threshold_bp"],
            funded_status=w["status"],
            lower_bp=w["lower_bp"],
            upper_bp=w["upper_bp"],
            margin=w["margin"],
            steps=len(example),
            left_slack=w["min_slack"][l],
            right_slack=w["min_slack"][r],
            after_last_signal=after,
        )
        summary.append(row)
        for bp in feed.LEVELS:
            k = str(bp)
            z = app.assess(c, bp)
            p = z["price"]
            require(
                p["margin"] == a["levels"][k] == ctl["shared"]["levels"][k],
                "ценовая граница",
            )
            if c["window"] == feed.ALL:
                for b in (l, r):
                    require(
                        all(
                            z["cash"][b][field] == v
                            for field, v in cash[b]["levels"][k].items()
                        ),
                        "касса за год",
                    )
            if bp == 10:
                require(
                    w["at_10"]["min_slack"]
                    == {b: z["cash"][b]["min_slack"] for b in (l, r)},
                    "касса при 10 б.п.",
                )
                if c["id"] == "B-H/ALL":
                    files["example.txt"] = (app.describe(z) + "\n").encode()
                    files["thresholds.svg"] = chart(row, cash).encode()
            levels.append(
                dict(
                    id=c["id"],
                    bp=bp,
                    low=p["low"],
                    high=p["high"],
                    directed_margin=p["margin"],
                    uniform_margin=ctl["uniform"]["levels"][k],
                    independent_margin=ctl["independent"]["levels"][k],
                    left_slack=z["cash"][l]["min_slack"],
                    right_slack=z["cash"][r]["min_slack"],
                    left_first=z["cash"][l]["first_short"],
                    right_first=z["cash"][r]["first_short"],
                    sign=p["status"],
                    funded=z["funded_everywhere"],
                    both=z["both"],
                )
            )
    files.update(
        {
            "summary.csv": csv_bytes(summary),
            "levels.csv": csv_bytes(levels),
            "steps.csv": csv_bytes(steps),
            "cash.csv": csv_bytes(
                [
                    dict(
                        book=b,
                        **{
                            k: row[k]
                            for k in (
                                "threshold_bp",
                                "signal",
                                "slack_before",
                                "slack_at",
                            )
                        },
                        **row["levels"]["10"],
                    )
                    for b, row in cash.items()
                ]
            ),
        }
    )
    return files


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
        print("MATCH R209", len(files), "files, 81 levels, 9 pair comparisons")
