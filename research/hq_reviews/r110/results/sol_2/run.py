"""Сборка проверки версий, временной изоляции и ошибок соединения."""

import argparse
import csv
import gzip
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import tempfile


TASK = Path("research/hq_reviews/r110")
ROLE = Path(__file__).resolve().parent
BASE = "d9972a13ce8cf3ef0d4a2895d3c919af515b03db"
CUTS = (299, 300, 301, 302, 599)


def load(name):
    path = ROLE / f"{name}.py"
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_rows(stream, fields, rows):
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        _write_rows(file, rows[0].keys(), rows)


def truncate(path, rows, asof, fields):
    prefix = [row for row in rows if row["published"] <= asof]
    with gzip.open(path, "wt", newline="", encoding="utf-8") as file:
        _write_rows(file, fields, prefix)
    return len(prefix)


def prefix_checks(rows, full, inputs, inspector, versions):
    result = []
    with tempfile.TemporaryDirectory() as temp:
        for asof in CUTS:
            path = Path(temp) / "tape.csv.gz"
            written = truncate(path, rows, asof, inputs.TAPE_FIELDS)
            trimmed = inputs.tape(path)
            if len(trimmed) != written or any(row["published"] > asof for row in trimmed):
                raise ValueError(f"STOP prefix/{asof}/contents")
            book = versions.build(trimmed)
            count = 0
            before_end = 0
            for key in versions.KEYS:
                for end in range(max(1, asof - 2), min(versions.LAST, asof + 1) + 1):
                    expected = inspector.snapshot(full, key, end, asof, versions)
                    result_view = inspector.snapshot(book, key, end, asof, versions)
                    if expected != result_view:
                        raise ValueError(f"STOP prefix/{key}/{end}/{asof}")
                    count += 1
                    before_end += int(asof < end)
            result.append(dict(asof=asof, full_rows=len(rows), retained_rows=written, removed_rows=len(rows) - written,
                               checks=count, before_end_checks=before_end, equal=count))
    return result


def calculate(repo):
    inputs, versions, diagnostics, inspector = (load(name) for name in ("inputs", "versions", "diagnostics", "inspect_step"))
    root = repo / TASK
    shared = root / "shared"
    rows = inputs.tape(shared / "tape.csv.gz")
    reference = inputs.reference(shared / "versions.csv.gz")
    full, backward = versions.build(rows), versions.build(reversed(rows))
    checked = diagnostics.compare(full, backward, reference, versions)
    groups, triples, first, prices = checked
    ticker, witnesses = diagnostics.ticker_joins(prices)
    collisions = diagnostics.ticker_collisions(full, versions)
    alias_history = diagnostics.ticker_history(full, versions)
    cuts = diagnostics.publication_cuts(rows, versions.LAST)
    prefix = prefix_checks(rows, full, inputs, inspector, versions)
    views = [inspector.snapshot(full, "X00", 300, asof, versions) for asof in (299, 300, 301, 302)]
    views.append(inspector.snapshot(full, "X00", 599, 599, versions))
    summary = {
        "revision": BASE, "python": "CPython 3.13", "scope": "SYNTHETIC_ONLY",
        "input_manifest_sha256": sha256((root / "sol_2.sha256").read_bytes()).hexdigest(),
        "market_admission": "STOP", "market_result": "UNKNOWN", "market_years_completed": 0,
        "units": {"money": "conditional_cent", "calendar": "TEST_step", "revision": "positive_integer"},
        "tape": cuts[-1], "checks": {"reference": len(reference), "reversed": len(reference),
                                   "physical_prefix": sum(row["checks"] for row in prefix)},
        "undated_groups": groups, "undated_triples": triples, "first_undated_difference": first,
        "ticker_joins": ticker, "ticker_examples": witnesses, "ticker_collisions": collisions,
        "ticker_history": alias_history,
        "prefix_checks": prefix,
    }
    tables = {"cuts": cuts, "undated_groups": groups, "ticker": ticker, "prefix_check": prefix,
              "ticker_reuse": alias_history["false_continuations"],
              "ticker_anchors": alias_history["original_ticker_filter"]}
    return tables, summary, views


def build(repo, output):
    tables, summary, views = calculate(repo)
    section, inspector = load("section"), load("inspect_step")
    output.mkdir(parents=True)
    for name, rows in tables.items():
        write_csv(output / f"{name}.csv", rows)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                         encoding="utf-8")
    (output / "section.md").write_text(section.render(summary, views), encoding="utf-8")
    current = next(view for view in views if view["end"] == 300 and view["asof"] == 301)
    (output / "inspect_x00_301.json").write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text = "\n\n".join(inspector.render(view).rstrip() for view in views) + "\n"
    (output / "inspect_cases.txt").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
