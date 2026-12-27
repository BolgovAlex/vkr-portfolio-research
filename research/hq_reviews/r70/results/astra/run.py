"""Три годовых старта прежней версии и отдельная сверка общего горизонта 2020"""

import csv
import hashlib
import json
import sys
from fractions import Fraction as Q
from math import prod
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

from archive import METHODS, boundaries, decompose, index, require, validate_year
from metrics import PAIRS, REF, YEARS, compare, flags, log_bp, segment, statistics, usd
from chapter import figure, section

BASE = "1358088f23896d74c70a446abfb5559f983ca302"
MANIFEST = "19f43fad1dbb8b2e2a5e94fc9735cc0d86c1e704283d95c17549ee34ac05ed7f"
P = Path("research/hq_reviews/r70")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def inputs(root):
    manifest = HERE / "inputs.sha256"
    require(sha(manifest) == MANIFEST, "STOP INPUT_MANIFEST")
    for record in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = record.split("  ", 1)
        require(sha(root / name) == expected, "STOP " + name)
    archive = {name: read(root / P / "archive" / (name + ".csv"))
               for name in ("books", "daily", "signals", "packets", "fills")}
    archive["fields"] = read(root / P / "fields.csv")
    require(all(r["year"] in YEARS for rows in archive.values() for r in rows),
            "STOP OUT_OF_SCOPE")
    return archive, read(root / P.parent / "r68/shared/accounts.csv")


def current_2020(rows, expected):
    require({r["model"] for r in rows} == set(METHODS), "CURRENT_POLICIES")
    require(len(expected) == 253 and expected[0] == "2019-12-31"
            and expected[-1] == "2020-12-30", "COMMON_HORIZON")
    result = {}
    for model in METHODS:
        series = index([r for r in rows if r["model"] == model], "date")
        require(sorted(series) == expected, "CURRENT_DATES_" + model)
        values = {d: Q(int(series[d]["nav_micro"]), 10**6) for d in expected}
        require(values[expected[0]] == 100_000 and min(values.values()) > 0, "CURRENT_NAV_" + model)
        result[model] = values
    return result


def compare_2020(archive, current, pair):
    first, cut, last = "2019-12-31", "2020-12-30", "2020-12-31"
    full = segment(archive, pair, first, last)
    old = segment(archive, pair, first, cut)
    day = segment(archive, pair, cut, last)
    new = segment(current, pair, first, cut)
    require(old["ratio"] * day["ratio"] == full["ratio"], "DECEMBER_IDENTITY")
    change = new["ratio"] / old["ratio"]
    return dict(pair=pair, status="OK", reason="", start=first, common_end=cut, observations=253,
                archive_end=last, archive_full_bp=full["log_gap_bp"],
                archive_common_ratio=old["ratio"], archive_common_bp=old["log_gap_bp"],
                archive_common_usd=old["gap_change_usd"], archive_dec31_ratio=day["ratio"],
                archive_dec31_bp=day["log_gap_bp"], archive_dec31_usd=day["gap_change_usd"],
                removing_dec31_bp=log_bp(1 / day["ratio"]),
                removing_dec31_usd=usd(-Q(day["gap_change_usd"])),
                removal_changes_sign=compare(old["ratio"], 1) != compare(full["ratio"], 1),
                current_common_ratio=new["ratio"], current_common_bp=new["log_gap_bp"],
                current_common_usd=new["gap_change_usd"], current_minus_archive_bp=log_bp(change),
                current_minus_archive_usd=usd(Q(new["gap_change_usd"])-Q(old["gap_change_usd"])),
                version_changes_sign=compare(old["ratio"], 1) != compare(new["ratio"], 1))


def stability(data, pair):
    if set(data) != set(YEARS):
        return dict(pair=pair, status="UNKNOWN", reason="INCOMPLETE_YEARS")
    if any(v["split_status"] != "OK" for v in data.values()):
        return dict(pair=pair, status="UNKNOWN", reason="UNKNOWN_BOUNDARY")
    inner = prod(r["inner_ratio"] for r in data.values())
    full = prod(r["ratio"] for r in data.values())
    changes = [y for prev, y in zip(YEARS, YEARS[1:]) if data[prev]["sign"] != data[y]["sign"]]
    return dict(pair=pair, status="OK", reason="", sign_changes=" ".join(changes) or "NONE",
                mean_full_bp=log_bp(full, 3), mean_inner_sum_bp=log_bp(inner, 3),
                mean_edge_sum_bp=log_bp(full / inner, 3),
                mean_sign_changed=compare(full, 1) != compare(inner, 1),
                years_changed=sum(r["edges_change_sign"] for r in data.values()),
                min_year_sign=min(r["sign"] for r in data.values()),
                max_year_sign=max(r["sign"] for r in data.values()))


def compute(data, current_rows):
    tables = dict(books=[], executions=[], matches=[], years=[], segments=[],
                  sensitivity=[], stability=[], comparison_2020=[])
    valid = {pair: {} for pair in PAIRS}
    archive_2020 = None
    for year in YEARS:
        try:
            nav, arrivals, checks = validate_year(data, year)
        except (ValueError, KeyError, ZeroDivisionError) as exc:
            tables["years"].extend(dict(year=year, pair=pair, status="STOP", reason=str(exc))
                                   for pair in PAIRS)
            continue
        if year == "2020":
            archive_2020 = nav
        tables["books"].extend(checks)
        for model, records in arrivals.items():
            tables["executions"].extend(dict(year=year, model=model, packet=i, **r)
                                        for i, r in enumerate(records, 1))
        identity = {}
        for pair in PAIRS:
            key = dict(year=year, pair=pair)
            matched = boundaries(arrivals, pair)
            tables["matches"].extend(key | r for r in matched)
            result, parts = decompose(nav, pair, matched)
            valid[pair][year] = result
            identity[pair] = result["ratio"]
            tables["years"].append(dict(key, status="OK", reason="", source_status=checks[0]["source_status"],
                                        transitions=len(nav["B"])-1, ref_bp=log_bp(REF), **result))
            tables["segments"].extend(key | r for r in parts)
        require(identity["B-M"] == identity["B-H"] * identity["H-M"], "PAIR_IDENTITY")
    for pair in PAIRS:
        tables["sensitivity"].extend(statistics(valid[pair], pair))
        tables["stability"].append(stability(valid[pair], pair))
    try:
        if archive_2020 is None:
            raise ValueError("ARCHIVE_2020_STOP")
        new = current_2020(current_rows, sorted(archive_2020["B"])[:-1])
        tables["comparison_2020"] = [compare_2020(archive_2020, new, pair) for pair in PAIRS]
    except (ValueError, KeyError, ZeroDivisionError) as exc:
        tables["comparison_2020"] = [dict(pair=pair, status="UNKNOWN", reason=str(exc)) for pair in PAIRS]
    return tables


def save_tables(out, tables):
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if not rows:
            continue
        keys = list(dict.fromkeys(k for row in rows for k in row))
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=keys, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def main(root, out):
    tables = compute(*inputs(root))
    save_tables(out, tables)
    complete = all(r["status"] == "OK" for r in tables["stability"] + tables["comparison_2020"])
    if complete:
        (out / "figure.svg").write_text(figure(tables), encoding="utf-8")
        text = section(tables)
    else:
        text = "UNKNOWN - границы или полные старты не подтверждены, см. years.csv и comparison_2020.csv\n"
    (out / "section.md").write_text(text, encoding="utf-8")
    summary = dict(version="1.0", base=BASE, input_manifest_sha256=MANIFEST,
                   archive_scope="US_ARCHIVE_2019_2021_DEVELOPMENT", annual_starts=list(YEARS),
                   status="OK" if complete else "UNKNOWN", initial_usd=100_000, fee_bp=3,
                   rows={k: len(v) for k, v in tables.items()},
                   common_end="2020-12-30", abs_error_bp="1e-15", annual_ref_bp=log_bp(REF),
                   current_2019="UNKNOWN", current_2021="UNKNOWN", current_2020_dec31="UNKNOWN",
                   historical_execution="UNKNOWN", independent_validation="UNKNOWN",
                   inference_other_years="UNKNOWN", source_status_2020="ABSENT",
                   new_runs="NOT_GRANTED", new_trading_runs=0, E_C="NOT_GRANTED",
                   strict_admission="STOP", continuous_trajectory="NOT_CONSTRUCTED")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = [sha(f) + "  " + f.name + "\n" for f in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
