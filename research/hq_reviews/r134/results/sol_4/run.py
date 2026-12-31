"""Запуск одного опыта R134 Sol 4 и запись открытых агрегатов"""

import csv
import json
import sys
from pathlib import Path

from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r134 import feed
from r134.results.sol_4.report import section
from r134.results.sol_4.study import study

BASE = "04689b93fe01160e8ccb3f9e99b1a50361aa6ea3"
CONTRACT_TABLES = {
    "comparisons": "brier.csv", "calibration": "calibration.csv", "outcomes": "outcomes.csv",
    "purchase_exposure": "purchases.csv",
}


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(repo, output, data):
    if not (repo / "research/hq_reviews/r134/CONTRACT.md").is_file():
        raise ValueError("Нужен корень частичной копии R134")
    output.mkdir(parents=True, exist_ok=False)
    with threadpool_limits(limits=1):
        summary = study(
            iter(feed.signals(data)), days=feed.DAYS, names=feed.FIELDS, strict_end=feed.STRICT_END,
        )
    summary["base_sha"] = BASE
    summary["last_allowed_close"] = feed.END
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    for key, file in CONTRACT_TABLES.items():
        table(output / file, summary[key])
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    print(json.dumps({key: summary[key] for key in ("status", "scope", "profile_counts")}, allow_nan=False))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO NEW_OUTPUT R134_DATA")
    main(*(Path(value) for value in sys.argv[1:]))
