"""Взять только первые 264 записи разработки из агрегата S02"""

import csv
import hashlib
import io
import sys
from itertools import islice
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "stages/s02/reconciled_coverage/coverage_by_month.csv"
FIELDS = "signal_date signal_at_utc membership_cohort expected_cohort_positions outcome_scope original_admitted quarantined_admissions additional_analytical_round2 additional_analytical_round3".split()


def project(file, dest):
    raw = b"".join(islice(file, 265))
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8")))
    data = list(reader)
    if len(data) != 264:
        raise ValueError("STOP размер префикса")
    for i, r in enumerate(data):
        if (
            r["outcome_scope"] != "development"
            or r["signal_date"][:7] != f"{2000 + i // 12}-{1 + i % 12:02}"
        ):
            raise ValueError(f"STOP строка {i + 1}")
    dest.mkdir()
    with (dest / "cohorts.csv").open("x", encoding="utf-8", newline="") as out:
        w = csv.DictWriter(out, FIELDS, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(data)
    (dest / "prefix.sha256").write_text(hashlib.sha256(raw).hexdigest() + "\n", encoding="ascii")


if __name__ == "__main__":
    with SOURCE.open("rb", buffering=0) as src:
        project(src, Path(sys.argv[1]))
