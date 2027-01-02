"""R208. Вклад каждой бумаги и источники изменения стоимости без новых решений"""

import argparse, csv, io, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r208 import feed
from r208.feed import require
from r208.acceptance import app
from r208.acceptance.figure import chart


def build():
    summary = []
    assets = []
    daily = []
    files = {}
    for pair in feed.PAIRS:
        phases = []
        for window in feed.WINDOWS:
            z, issues, days = app.compare(pair, window)
            summary.append(z)
            for k, v in issues.items():
                assets.append(dict(pair=pair, window=window, security=k, **v))
            if window != feed.ALL:
                phases.append(z)
                continue
            require(
                phases[0]["closing"] == phases[1]["opening"]
                and phases[0]["end"] == phases[1]["begin"]
                and all(z[k] == sum(x[k] for x in phases) for k in app.AMOUNTS),
                "связь частей",
            )
            daily.extend(dict(pair=pair, **d) for d in days)
            if pair == "B-H":
                require(
                    z["net"] > 0
                    and z["residual"]
                    == z["net"] - max(v["net"] for v in issues.values()),
                    "первичный критерий",
                )
                files["contributions.svg"] = chart(z, issues).encode()
                files["example.txt"] = (
                    app.describe(z, issues, z["top"]) + "\n"
                ).encode()
    files.update(
        {
            "summary.csv": csv_bytes(summary),
            "issues.csv": csv_bytes(assets),
            "daily.csv": csv_bytes(daily),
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
        print("MATCH R208", len(files), "files, 756 accounts, 9 pair comparisons")
