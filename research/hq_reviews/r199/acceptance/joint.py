"""Сопоставление защищенных пакетов и их подтверждений на открытом счете TEST"""

import argparse, csv, io, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r199.acceptance import app
from r199.acceptance.figure import chart
from r199.feed import require, cases, CENT
from fractions import Fraction


def build():
    summary = []
    names = []
    receipts = []
    example = None
    for key, s, r in cases():
        p = app.protect(s, r, key)
        row = dict(
            case=key,
            status=p["status"],
            original=p["initial_value"],
            first_bad_bp=p["first_bad_bp"],
            upper=p["upper"],
            exact=p.get("turnover"),
            common=p.get("common_value"),
            cut=None,
            extra=None,
            share=None,
            reserve=p.get("reserve"),
            free=p.get("free"),
            common_reserve=p.get("common_reserve"),
            full_deposit=p["deposit"],
            empty_deposit=p["empty_deposit"],
            binding=" ".join(p["binding"]),
            composition=None,
        )
        summary.append(row)
        if p["ticket"] is None:
            continue
        row.update(
            cut=row["original"] - row["exact"],
            extra=row["exact"] - row["common"],
            share=str(Fraction(row["exact"], row["original"]))
            if row["original"]
            else None,
        )
        diff = []
        for k, (qty, price) in sorted(p["initial"].items()):
            x = p["buys"].get(k, 0)
            a = p["proportional"].get(k, 0)
            mark = s["marks"][k]
            names.append(
                dict(
                    case=key,
                    name=k,
                    mark_cents=mark,
                    limit_cents=price,
                    original=qty,
                    exact=x,
                    common=a,
                    delta=x - a,
                    amount=(x - a) * mark * CENT,
                )
            )
            diff.append(x - a)
        require(
            row["extra"] == sum(z["amount"] for z in names if z["case"] == key),
            "сумма разностей",
        )
        row["composition"] = (
            "TRADEOFF"
            if any(q < 0 for q in diff)
            else "SUPERSET"
            if any(diff)
            else "SAME"
        )
        if key == "B/full/100":
            example = app.describe(p)
        for mode in app.feed.MODES:
            a = app.verified_reply(s, p, app.simulated(p, mode))
            require(
                a["spent"] + a["released"] == p["reserve"]
                and a["spent"] + a["free"] == s["cash"],
                "касса",
            )
            receipts.append(
                dict(
                    case=key,
                    reply=mode,
                    spent=a["spent"],
                    released=a["released"],
                    free=a["free"],
                )
            )
    require(len(summary) == 36 and len(receipts) == 36 and example, "охват")
    return {
        "summary.csv": csv_bytes(summary),
        "orders.csv": csv_bytes(names),
        "replies.csv": csv_bytes(receipts),
        "example.txt": (example + "\n").encode(),
        "guard.svg": chart(summary).encode(),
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
        print("MATCH R199", len(files), "files, 36 cases, 36 replies")
