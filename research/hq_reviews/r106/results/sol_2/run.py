"""Сборка статической проверки TEST и календаря архивных входов."""

import argparse
import csv
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


TASK = Path("research/hq_reviews/r106")
ROLE = Path(__file__).resolve().parent
BASE = "5560732d81101d50be68f4248427688fbb1d0b02"
MODELS = ("H", "B", "M")


def load(name):
    path = ROLE / f"{name}.py"
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _number(row, field, key, nullable=False):
    value = row.get(field)
    if value in ("", None):
        if nullable:
            return None
        raise ValueError(f"UNKNOWN {key}/{field}")
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f"STOP {key}/{field}") from error


def _package_key(row):
    model = row.get("model")
    step = _number(row, "step", "packages")
    if model not in MODELS or not 0 <= step < 600:
        raise ValueError(f"STOP packages/{model}/{step}")
    return model, step


def read_test(shared):
    packages = {}
    with (shared / "packages.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            key = _package_key(row)
            if key in packages:
                raise ValueError(f"STOP packages/duplicate/{key}")
            nav, opening, *control = (_number(row, field, key) for field in ("nav", "opening", "reserve", "old80", "old10"))
            packages[key] = (dict(nav=nav, opening=opening, rows={}), tuple(control))
    keys = [(model, step) for model in MODELS for step in range(600)]
    if packages.keys() != set(keys):
        raise ValueError("STOP packages/calendar")
    lines = 0
    with (shared / "signals.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            key = _package_key(row)
            issue = row.get("key")
            if key not in packages or not issue:
                raise ValueError(f"STOP signals/{key}/{issue}")
            positions = packages[key][0]["rows"]
            if issue in positions:
                raise ValueError(f"STOP signals/duplicate/{key}/{issue}")
            positions[issue] = {
                name: _number(row, name, (key, issue), nullable=name == "limit")
                for name in ("old", "mark", "sent", "limit")
            }
            lines += 1
    if lines != 19_752 or any(not problem["rows"] for problem, _ in packages.values()):
        raise ValueError("STOP signals/grid")
    return [(model, step, *packages[model, step]) for model, step in keys]


def read_coverage(shared, historical):
    expected = {f"{year}-{month:02d}" for year in range(historical.FIRST, historical.LAST + 1)
                for month in range(1, 13)}
    months = {}
    with (shared / "coverage.csv").open(newline="", encoding="utf-8") as source:
        for row in csv.DictReader(source):
            month = row.get("return_month")
            if month in months or month not in expected:
                raise ValueError(f"STOP coverage/{month}")
            values = {field: _number(row, field, month, nullable=field != "mask")
                      for field in ("mask", "h60", *historical.SERIES)}
            h60, x60, single = (values[field] for field in ("h60", *historical.SERIES))
            if values["mask"] not in (0, 1) or any(value < 0 for value in (h60, x60, single) if value is not None):
                raise ValueError(f"STOP coverage/{month}/values")
            if x60 is not None and any(value is not None and value > x60 for value in (h60, single)):
                raise ValueError(f"STOP coverage/{month}/nesting")
            months[month] = values
    if months.keys() != expected:
        raise ValueError("UNKNOWN coverage/calendar")
    return months


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def calculate(repo):
    position, study, archive = (load(name) for name in ("position", "study", "historical"))
    shared = repo / TASK / "shared"
    packages = read_test(shared)
    account, metrics, counts, witnesses = study.study(packages, position.position)
    months = read_coverage(shared, archive)
    annual = archive.annual(months)
    runs = archive.consecutive(annual)
    summary = {
        "revision": BASE, "python": "CPython 3.13",
        "input_manifest_sha256": sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest(),
        "market_admission": "STOP", "market_result": "UNKNOWN", "confirmed_market_years": 0,
        "units": {"amount": "microUSD", "mark": "cent", "slack": "10 * microUSD", "relative": "bp"},
        "test": {"states": len(packages), "evaluations": len(account), "price": "LIMIT",
                 "counts": counts, "metrics": metrics, "witnesses": witnesses},
        "archive": {"months": len(months), "mask_months": sum(row["mask"] for row in months.values()),
                    "h60_unknown_months": sum(row["h60"] is None for row in months.values()), "runs": runs},
    }
    return account, metrics, annual, runs, summary


def build(repo, output):
    account, metrics, annual, runs, summary = calculate(repo)
    section = load("section")
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in (("account", account), ("models", metrics), ("years", annual), ("runs", runs)):
        write_csv(output / f"{name}.csv", rows)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section.render(summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
