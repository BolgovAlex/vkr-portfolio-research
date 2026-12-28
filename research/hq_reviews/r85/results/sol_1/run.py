"""Воспроизвести статические границы Марковица R85 для 2019 и 2021 годов"""

from argparse import ArgumentParser
from collections import Counter
import csv
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bounds import MODEL, REVIEW_DIR, YEARS, analyze
from report import COMPARISON_FIELDS, section, summarize, synthetic_examples


ROUND = REVIEW_DIR / "r85"
R81 = REVIEW_DIR / "r81"
R82 = REVIEW_DIR / "r82"
REVISION = "8877743493ab263c1388b2952ccb81dbcd6333aa"
MANIFEST_SHA256 = "c399e6909649e3027946585a306cd827a32878936b61d4f7e5969e798349f2fa"
BOUND_FIELDS = ("year", "signal", "model", "security_id", "variant", "ordinal",
                "separate_sha256", "once_sha256", "upper_separate", "upper_once", "upper", "status")
COMPONENT_FIELDS = ("year", "signal", "model", "security_id", "variant", "ordinal", "mode", "mean",
                    "covariance_support", "covariance_term", "own_variance", "abs_mean_bound", "variance_bound",
                    "capital_derivative_bound", "capital_term", "upper")
MATRIX_FIELDS = ("year", "signal", "model", "method", "replaced", "separate_sha256", "once_sha256",
                 "separate_min_return", "once_min_return", "separate_gross_lower", "once_gross_lower",
                 "separate_floor_proven", "once_floor_proven")
ISOLATION_FIELDS = ("year", "signal", "future_signals_removed", "status")


def read_json(path):
    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError(f"{path.name}: повтор ключа")
        return result

    def finite_only(value):
        raise ValueError(f"{path.name}: неконечное число {value}")

    return json.loads(path.read_bytes(), object_pairs_hook=unique, parse_constant=finite_only)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def write_csv(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, columns, lineterminator="\n", restval="UNKNOWN")
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def verified_inputs(root):
    manifest = (root / ROUND / "sol_1.sha256").read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST_SHA256:
        raise ValueError("не совпала опись Sol 1")
    expected = dict((path, digest) for digest, path in (line.split(maxsplit=1) for line in manifest.decode().splitlines()))
    for path, digest in expected.items():
        if sha256((root / path).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{path}: не совпал SHA-256")
    return expected


def checked_windows(root):
    calendar = read_csv(root / R82 / "shared/calendar.csv")
    windows = sorted(read_csv(root / R82 / "shared/schedule.csv"), key=lambda row: (row["year"], row["signal"]))
    if Counter(row["year"] for row in windows) != dict.fromkeys(YEARS, 12):
        raise ValueError("неполная сетка окон")
    if len({(row["year"], row["date"]) for row in calendar}) != len(calendar):
        raise ValueError("повтор ключа календаря")
    for year in YEARS:
        trading = sorted(row["date"] for row in calendar if row["year"] == year and row["trading"] == "1")
        signals = sorted(row["date"] for row in calendar if row["year"] == year and row["signal"] == "1")
        selected = [row for row in windows if row["year"] == year]
        start, end = f"{int(year)-1}-12-31", f"{year}-12-31"
        if len(trading) != 253 or trading[0] != start or trading[-1] != end or not set(signals) <= set(trading):
            raise ValueError(f"{year}: не совпала торговая сетка")
        if [row["signal"] for row in selected] != signals or signals[0] != start:
            raise ValueError(f"{year}: даты сигналов расходятся с календарем")
        for slot, (row, close) in enumerate(zip(selected, signals[1:] + [end], strict=True), 1):
            opening = trading[trading.index(row["signal"]) + 1]
            if (row["slot"], row["next_session"], row["end"]) != (str(slot), opening, close):
                raise ValueError(f"{year}/{row['signal']}: окно расходится с календарем")
    return windows


def signal_query(window, snapshots):
    signal = window["signal"]
    snapshot = snapshots.get(signal, {}).get("history")
    active = snapshot["forecast"]["ids"] if snapshot is not None else []
    return dict(year=window["year"], signal=signal, date=signal, model=MODEL,
                active=active, schedule=window, snapshot=snapshot)


def checked_isolation(window, source, report, path):
    signal = window["signal"]
    truncated = {day: objects for day, objects in source.items() if day <= signal}
    write_json(path, truncated)
    after_cut = analyze(signal_query(window, read_json(path)))
    if after_cut != report:
        raise ValueError(f"{window['year']}/{signal}: будущий снимок изменяет доступную оценку")
    return dict(year=window["year"], signal=signal, future_signals_removed=len(source) - len(truncated), status="OK")


def data_report(root):
    snapshots = {year: read_json(root / R81 / "shared" / f"signals_{year}.json") for year in YEARS}
    rows, components, matrices, checks, stops = [], [], [], [], []
    selected = None
    with TemporaryDirectory(prefix="r85-sol1-cut-") as directory:
        for window in checked_windows(root):
            year, signal = window["year"], window["signal"]
            source = snapshots[year]
            query = signal_query(window, source)
            report = analyze(query)
            if report["status"] != "OK":
                stops.append(dict(year=year, signal=signal, response=report))
                continue
            rows.extend(report["bounds"])
            components.extend(report["components"])
            matrices.append(report["matrices"])
            checks.append(checked_isolation(window, source, report, Path(directory) / f"{year}-{signal}.json"))
            if selected is None:
                selected = query
    return rows, components, matrices, checks, stops, selected


def refusal_probes(query):
    if query is None:
        return []
    order = dict(query, active=query["active"][::-1])
    missing = dict(query, snapshot=None)
    bad_hash = deepcopy(query)
    bad_hash["snapshot"]["matrix_sha256"]["once"] = "0" * 64
    probes = []
    for case, changed in (("column_order", order), ("missing_snapshot", missing), ("matrix_sha256", bad_hash)):
        result = analyze(changed)
        if result["status"] != "STOP" or set(result) != {"status", "issues"}:
            raise ValueError(f"проба {case} не остановлена")
        probes.append(dict(case=case, year=query["year"], signal=query["signal"], response=result))
    return probes


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    versions = verified_inputs(root)
    rows, components, matrices, checks, stops, selected = data_report(root)
    forms, comparisons = summarize(rows, components, matrices)
    synthetic = synthetic_examples()
    probes = refusal_probes(selected)
    result = dict(input_revision=REVISION, declared_input_manifest_sha256=MANIFEST_SHA256,
                  inputs=versions, status="STOP" if stops else "OK",
                  model=MODEL, matrix_mass="1/60", risk=3, by_year_and_all=forms,
                  physical_cut_checks=len(checks), probe_stops=len(probes), source_stops=len(stops),
                  optimizer_calls=0, market_paths=0, market_run=dict(status="STOP", reason="допуск только к статике"),
                  current_positions=dict(status="UNKNOWN", reason="входы содержат прогнозы без счета"))
    args.output.mkdir()
    for name, columns, values in (("bounds", BOUND_FIELDS, rows),
                                  ("components", COMPONENT_FIELDS, components),
                                  ("matrix_hashes", MATRIX_FIELDS, matrices),
                                  ("box_total", COMPARISON_FIELDS, comparisons),
                                  ("isolation", ISOLATION_FIELDS, checks)):
        write_csv(args.output / f"{name}.csv", columns, values)
    write_json(args.output / "summary.json", result)
    write_json(args.output / "refusals.json", dict(source_stops=stops, author_probes=probes))
    write_json(args.output / "synthetic_examples.json", synthetic)
    (args.output / "section.md").write_text(section(forms, components, synthetic), encoding="utf-8")
    print(f'{result["status"]}, срезов {len(matrices)}, оценок {len(rows)}, физических отсечений {len(checks)}')


if __name__ == "__main__":
    main()
