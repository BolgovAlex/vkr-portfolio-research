"""Поправки к оценкам при разрывах, дублирующихся датах и конкурирующих источниках"""

import csv
import json
import sys
from collections import Counter
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = spec_from_file_location("rule116", HERE / "rules.py")
rules = module_from_spec(spec)
spec.loader.exec_module(rules)


def project(folder, dest):
    dest.mkdir(exist_ok=True, parents=True)
    total = Counter()
    reasons = Counter()
    with (dest / "overlay.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(
            ["issue", "date", "main", "cta_first", "reason", "aux_disagrees"]
        )
        for rows, src, result in rules.sessions(folder):
            prev = {r["old"] for r in rows if r["old"]}
            total["keys"] += 1
            total["old_ambiguous"] += int(len(prev) > 1)
            total["old_missing"] += int(not prev)
            total["main_missing"] += int(not result["main"])
            total["cta_first_missing"] += int(not result["cta_first"])
            total["competing_supplement"] += result["aux_disagrees"]
            reasons[result["reason"]] += 1
            if len(prev) > 1:
                total["resolved_overlap"] += bool(result["main"])
            if not prev and result["main"]:
                total["new_marks"] += 1
            for r in rows:
                total["rows"] += 1
                if not r["old"]:
                    total["old_missing_rows"] += 1
                    if result["main"]:
                        total["new_" + r["quote"]] += 1
                elif not result["main"]:
                    total["previously_priced_rows_now_pending"] += 1
            if (
                not result["main"]
                or result["aux_disagrees"]
                or result["reason"] != "PATH"
                or any(not r["old"] for r in rows)
            ):
                writer.writerow(
                    (
                        rows[0]["issue"],
                        rows[0]["date"],
                        result["main"],
                        result["cta_first"],
                        result["reason"],
                        result["aux_disagrees"],
                    )
                )
                total["overlay_keys"] += 1
    (dest / "counts.json").write_text(
        json.dumps(
            {"keys_by_rule": reasons, "coverage": total}, sort_keys=True, indent=2
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    project(HERE / "shared", Path(sys.argv[1]))
