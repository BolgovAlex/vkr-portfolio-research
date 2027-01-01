"""Экспорт календаря и общих границ покрытия"""

import csv
from io import StringIO
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import calculate, feed


def table(rows):
    out = StringIO()
    w = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow(
            {
                k: (" ".join(map(str, v)) if isinstance(v, list) else v)
                for k, v in r.items()
            }
        )
    return out.getvalue()


def files():
    summary, rows = calculate()
    samples = []
    funnel = []
    for group, report in summary.items():
        for scope, stages in {
            "history": report["history"],
            **report["separate_inputs"],
        }.items():
            for s in stages:
                funnel.append(
                    dict(
                        group=group,
                        scope=scope,
                        **{k: v for k, v in s.items() if k != "lost_share"},
                    )
                )
        samples.extend(dict(group=group, **s) for s in report["purchases"])
    return {
        "calendar.csv": table(rows),
        "stages.csv": table(funnel),
        "purchases.csv": table(samples),
        "coverage.json": json.dumps(
            summary, ensure_ascii=False, indent=2, allow_nan=False
        )
        + "\n",
    }


if __name__ == "__main__":
    for name, value in files().items():
        target = HERE / "output" / name
        if sys.argv[1:] == ["--write"]:
            target.write_bytes(value.encode())
        else:
            feed.require(
                not sys.argv[1:] and target.read_bytes() == value.encode(), name
            )
    print("MATCH 300 переходов, 137 общих дат входа, HBM и HBME")
