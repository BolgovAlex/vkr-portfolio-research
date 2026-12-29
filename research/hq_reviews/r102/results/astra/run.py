"""Воспроизводимая статическая проверка R102 Astra на проекциях штаба"""

import csv
import gzip
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gaps import FILTERS, compare, eligibility, groups, support
from history import Stop, join_after, shift
from panel import BASE, FLAGS, MANIFEST, decisions, horizons, key_rows, load, report


def retrospective(archive, writer):
    groups_all, by_filter, origins = [], [], []
    for m in sorted(archive.outcomes):
        snap = archive.snapshots[m]
        end = archive.ends[shift(m, 1)]
        checks = join_after(snap, end, archive.outcomes[m])
        examples = list(key_rows(snap, end, checks))
        writer.writerows(examples)
        strict = sum(e["strict"] for e in examples)
        retained = sum(e["member_end"] for e in examples)
        origins.append(dict(month=m, signal=snap.signal, month_end=end,
                            rows=len(snap.groups), p_count=len(snap.p), basic=len(examples),
                            no_adj=len(snap.p) - len(examples), removed_spell=len(examples) - retained,
                            removed_source=retained - strict, strict=strict,
                            in_y25=int(m >= "1996-12"), first_possible=shift(m, 2)
                            if m <= "2021-09" else ""))
        if m >= "1996-12":
            groups_all.extend(groups(snap, checks))
            by_filter.extend(eligibility(snap, checks))
    return groups_all, by_filter, origins


def summarize(archive, months, origins, starts, contrasts, filters, windows):
    y25 = [r for r in origins if r["in_y25"]]
    minima = {}
    for key in ("h60_count", "h60_strict_count"):
        found = [(r[key], r["month"]) for r in months if r[key] != ""]
        minima[key] = dict(zip(("count", "month"), min(found))) if found else "UNKNOWN"

    def gaps(table):
        return {r["feature"] + "_" + r["horizon"]: r["gap_pp"] for r in table
                if r["period"] == "1997-2021" and r["weighting"] == "monthly"}

    return {
        "scope": "US_RECONSTRUCTED_SERIES_ONLY", "role": "astra",
        "base_sha": BASE, "manifest_sha256": MANIFEST,
        "clock": "month_end < signal", "window": "t-61..t-2",
        "calendar_months": len(archive.ends), "membership_months": len(archive.snapshots),
        "checkable_origins": len(origins), "signal_months": len(months),
        "control_only": max(archive.ends.values()), "catalog_keys": sum(o["basic"] for o in origins),
        "y25": {k: sum(r[k] for r in y25) for k in ("rows", "p_count", "basic", "no_adj",
                                                   "removed_spell", "removed_source", "strict")},
        "history": starts, "width_min": minima,
        "gained_vs_cut": sum(r["train60"] - r["train60_cut2000"] for r in months),
        "monthly_gap_5_minus_1_pp": gaps(contrasts), "monthly_excluded_P_pp": gaps(filters),
        "horizons": windows, "historical_version": "UNKNOWN", "security_identity": "UNKNOWN",
        "market_status": "UNKNOWN", "execution": "UNKNOWN", "training_run": "STOP",
        "trading_run": "STOP", "new_account_years": 0, "status": "KEY_DIAGNOSTIC_ONLY",
    }


def save(target, rows):
    with target.open("w", encoding="utf-8", newline="") as out:
        names = list(dict.fromkeys(k for row in rows for k in row))
        writer = csv.DictWriter(out, fieldnames=names, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, out):
    from manuscript import section

    axis, archive = load(root)
    months, diagnostics = decisions(axis, archive)
    starts = [report(months, flag) for flag in FLAGS]
    windows = list(horizons(axis, archive, months))
    # Окончательная таблица проверок будущего создается после всех 300 отсечек
    with (out / "examples.csv.gz").open("wb") as file, \
            gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=0) as zipped, \
            io.TextIOWrapper(zipped, encoding="utf-8", newline="") as text:
        writer = csv.DictWriter(text, fieldnames=("signal", "series", "spell", "month_end",
                                "member_end", "same_source_end", "strict"), lineterminator="\n")
        writer.writeheader()
        grouped, by_filter, origins = retrospective(archive, writer)
    totals = list(support(grouped))
    contrasts = list(compare(grouped))
    filters = list(compare(by_filter, ("mom252",), FILTERS))
    summary = summarize(archive, months, origins, starts, contrasts, filters, windows)
    fields = ("month", "return_month", "rows", "p_count", "train60", "train60_strict",
              "train60_cut2000")
    panel = [{k: row[k] for k in fields} for row in months]
    width = [{k: v for k, v in row.items() if k not in fields or k == "month"} for row in months]
    for name, rows in (("months", panel), ("width", width), ("availability", diagnostics),
                       ("starts", starts),
                       ("windows", windows), ("origins", origins), ("groups", grouped),
                       ("totals", totals), ("contrasts", contrasts), ("eligibility", by_filter),
                       ("filters", filters)):
        save(out / (name + ".csv"), rows)
    prose = section(summary, months, diagnostics, totals, contrasts, filters)
    (out / "section.md").write_text(prose, encoding="utf-8")
    return summary


def main(root, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        summary = run(root, out)
    except (Stop, ValueError, KeyError, FileNotFoundError) as error:
        summary = dict(status="STOP", reason=str(error) if isinstance(error, Stop)
                       else type(error).__name__, base_sha=BASE,
                       trading_run="STOP", training_run="STOP", market_status="UNKNOWN")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False)
                                       + "\n", encoding="utf-8")
    print(summary["status"])
    return int(summary["status"] == "STOP")


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
