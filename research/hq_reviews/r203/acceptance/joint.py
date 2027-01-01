"""R203. Цена недобора и фактические для модели деньги по датам решений"""

from fractions import Fraction as Q
import argparse, csv, io, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r203.acceptance import app
from r203.feed import require, cases, bp
from r203.acceptance.figure import chart


def summary(rows, key):
    rs = [r for r in rows if key in ("ALL", r["phase"], r["id"][0])]
    return dict(
        group=key,
        decisions=len(rs),
        reversals=sum(r["reversal"] == "YES" for r in rs),
        no=sum(r["reversal"] == "NO" for r in rs),
        unknown=sum(r["reversal"] == "UNKNOWN" for r in rs),
        dates_reversed=len({r["id"][2:] for r in rs if r["reversal"] == "YES"}),
        exact=sum(r["total"] is not None for r in rs),
        opposite_nav=sum(r["opposite"] == "YES" for r in rs),
        insufficient=sum(Q(r["shortfall_lo"]) > 0 for r in rs),
        early_flip=sum(
            Q(r["shortfall_lo"]) > 0 and r["early_cover"] == "PASS" for r in rs
        ),
    )


def build():
    packets = []
    lines = []
    forms = {}
    examples = []
    for c in cases():
        row = app.report(c)
        forms[c["id"]] = row.pop("formula")
        for key in ("execution", "cut", "rejected", "total"):
            row[key + "_bp"] = (
                str(bp(row[key], row["start"])) if row[key] is not None else None
            )
        packets.append(row)
        part = [dict(id=c["id"], **app.line(r)) for r in app.feed.lines(c)]
        lines.extend(part)
        for k in ("execution", "cut", "rejected"):
            vals = [r[k] for r in part]
            if None not in vals:
                require(sum(vals) == row[k], "вклад выпусков")
        if c["id"] in ("B/2020-04-30", "B/2020-02-28", "H/2020-01-31"):
            examples.append(
                app.describe(
                    app.inspect(
                        c["id"],
                        True,
                        "CUSIP.023135106" if c["id"] == "B/2020-04-30" else None,
                    )
                )
            )
    summary_rows = [
        summary(packets, k) for k in ("ALL", "MODEL", "PLAN_CLOSE_3", "H", "B", "M")
    ]
    require(len(lines) == 666 and len(packets) == 36, "объем")
    return {
        "summary.csv": csv_bytes(summary_rows),
        "packets.csv": csv_bytes(packets),
        "issues.csv": csv_bytes(lines),
        "forms.json": (json.dumps(forms, indent=2, sort_keys=True) + "\n").encode(),
        "example.txt": ("\n\n".join(examples) + "\n").encode(),
        "sign.svg": chart(packets).encode(),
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
        print("MATCH R203", len(files), "files, 36 packets, 666 issues")
