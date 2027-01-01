"""Расчет восстановления ограничений на счетах TEST"""

import argparse
import csv
from fractions import Fraction
import io
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r195 import feed
from r195.acceptance.app import diagnose, encode, render
from r195.feed import require


def select(row, fields):
    return {
        k: encode(row[k]) if isinstance(row[k], Fraction) else row[k]
        for k in fields.split()
    }


def quantities(x):
    return " ".join(f"{k}={q}" for k, q in sorted(x.items()))


def assemble():
    data = {name: [] for name in ("summary", "choices", "fills")}
    for key, s, rule, bp in feed.cases():
        result = diagnose(s, rule, bp)
        points = result["alternatives"]
        require(result["status"] == "PASS" and points, key)
        first, last = points[0], points[-1]
        effect = (
            "NO_CHOICE"
            if len(points) == 1
            else "SMALLER"
            if last["radius"] < first["radius"]
            else "LARGER"
            if last["radius"] > first["radius"]
            else "EQUAL"
        )
        data["summary"].append(
            dict(
                key=key,
                rule=rule,
                bp=bp,
                initial_nav=s["nav"],
                over=" ".join(result["over"]),
                inactive=" ".join(result["inactive"]),
                points=len(points),
                sells=quantities(first["sells"]),
                same_as_once=first["sells"] == feed.once(s, rule),
                initial_turnover=first["turnover"],
                initial_radius=encode(first["radius"]),
                alternative_deposit=last["deposit"],
                final_turnover=last["turnover"],
                final_radius=encode(last["radius"]),
                effect=effect,
            )
        )
        for point in points:
            data["choices"].append(
                dict(
                    key=key,
                    sells=quantities(point["sells"]),
                    **select(point, "deposit turnover slippage fee radius"),
                    binding=" ".join(point["binding"]),
                )
            )
        for mode in ("full", "half", "none"):
            r = result[mode]
            data["fills"].append(
                dict(
                    key=key,
                    confirmation=mode,
                    sells=quantities(r["sells"]),
                    **select(
                        r,
                        "admissible issue_ok total_ok exit_ok nav cash old_claims sale_claim equity turnover slippage slippage_bp fee residual minimum_deposit",
                    ),
                    first_loss=r["loss_at_zero_deposit"]["ALL"]["first_loss"],
                )
            )
    return data


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


def build():
    from r195.acceptance.figure import chart

    tables = assemble()
    files = {f"{k}.csv": csv_bytes(rows) for k, rows in tables.items()}
    files["choices.svg"] = chart(tables)
    files["example.txt"] = (
        render(diagnose(feed.accounts()["H/full"], "caps", 10)) + "\n"
    ).encode()
    return files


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
        print("MATCH R195", len(files), "files, 54 cases, 162 execution scenarios")
