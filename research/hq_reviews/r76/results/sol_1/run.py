"""Воспроизвести расчеты Sol 1 на вымышленных годовых закрытиях"""

import argparse
import csv
import hashlib
import io
import json
import sys
from fractions import Fraction
from itertools import groupby
from pathlib import Path
from typing import Any


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from adapter import CALENDAR, process
from chapter import section
from examples import bound_examples, make_request


BASE = "ceceda5ab2e20e6132dc6ae6d36cf548f5961aba"
HQ = Path("research/hq_reviews")
SESSIONS = HQ / "r71/layout/sessions.csv"
INPUTS = (
    SESSIONS,
    HQ / "r74/M04_PROTOCOL.md",
    HQ / "r74/M04_PREPARATION.md",
    HQ / "r76/CONTRACT.md",
    HQ / "r76/HQ_REVIEW_R76.md",
)


def verify_inputs(root):
    entries = [line.split(maxsplit=1) for line in (ROLE / "inputs.sha256").read_text(encoding="utf-8").splitlines()]
    expected = {Path(path): digest for digest, path in entries}
    if expected.keys() != set(INPUTS) or len(entries) != len(INPUTS):
        raise ValueError("Набор описи расходится с закрепленными входами R76")
    verified, issues = {}, []
    for path in INPUTS:
        key = path.as_posix()
        try:
            data = (root / path).read_bytes()
        except FileNotFoundError:
            issues.append(dict(status="UNKNOWN", key=key, reason="Нет закрепленного входа"))
            continue
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected[path]:
            issues.append(dict(status="STOP", key=key, reason="Хеш входа изменился", observed=digest))
            continue
        if path == SESSIONS:
            rows = csv.DictReader(io.StringIO(data.decode("utf-8")))
            observed = tuple((row["signal"], row["date"]) for row in rows)
            if observed != CALENDAR:
                issues.append(dict(status="STOP", key=key, reason="Календарь в коде расходится с описью"))
                continue
        verified[key] = digest
    return verified, issues


def refusals():
    cases = {}
    incomplete = make_request("H")
    incomplete.update(complete=False, rows=incomplete["rows"][:22])
    cases["incomplete"] = dict(expected="UNKNOWN", edits=dict(complete=False, keep_first=22),
                               response=process(incomplete))
    for case, edit, expected in (
        ("missing_close", {"drop_date": "2020-01-03"}, "UNKNOWN"),
        ("missing_nav", {"date": "2020-01-03", "nav_micro": None}, "UNKNOWN"),
        ("duplicate", {"date": "2020-01-03", "replace_date": "2020-01-02"}, "STOP"),
        ("off_window", {"date": "2020-01-03", "buy_micro": 1}, "STOP"),
        ("invalid_concentration", {"date": "2020-01-03", "largest_micro": 0}, "STOP"),
    ):
        request = make_request("H")
        if "drop_date" in edit:
            request["rows"] = [row for row in request["rows"] if row["date"] != edit["drop_date"]]
        else:
            row = next(row for row in request["rows"] if row["date"] == edit["date"])
            for key, value in edit.items():
                if key != "date":
                    row["date" if key == "replace_date" else key] = value
        cases[case] = dict(expected=expected, edits=edit, response=process(request))
    return cases


def runs(request):
    observations = (
        (row["date"], 5 * row["equity_micro"] > 4 * row["nav_micro"] or 10 * row["largest_micro"] > row["nav_micro"])
        for row in request["rows"]
    )
    result = []
    for active, group in groupby(observations, key=lambda value: value[1]):
        if active:
            days = [day for day, _ in group]
            result.append(dict(first=days[0], last=days[-1], days=len(days)))
    return result


def denominator_comparison(books) -> dict[str, Any]:
    h, m = books["H"], books["M"]
    effective_nav = {
        model: Fraction(10_000 * books[model]["gross_micro"], Fraction(books[model]["signal_gross_bp"]))
        for model in ("H", "M")
    }
    return dict(
        gross_ratio=str(Fraction(h["gross_micro"], m["gross_micro"])),
        effective_nav_micro={model: str(value) for model, value in effective_nav.items()},
        effective_nav_ratio=str(effective_nav["H"] / effective_nav["M"]),
    )


def build(root: Path) -> dict[str, Any]:
    verified, issues = verify_inputs(root)
    receipt = dict(base=BASE, scope="SYNTHETIC_ONLY", market_admission="NOT_GRANTED", market_runs=0,
                   year_outcome="UNKNOWN", inputs_sha256=verified, issues=issues)
    if issues:
        receipt["status"] = "STOP" if any(item["status"] == "STOP" for item in issues) else "UNKNOWN"
        return {"receipt.json": receipt}

    requests = {model: make_request(model) for model in ("H", "B", "M")}
    books = {model: process(request) for model, request in requests.items()}
    errors = refusals()
    unexpected = [key for key, result in books.items() if result["status"] != "OK"]
    unexpected.extend(key for key, item in errors.items() if item["response"]["status"] != item["expected"])
    receipt.update(status="STOP" if unexpected else "OK", unexpected=unexpected,
                   successful_books=sum(result["status"] == "OK" for result in books.values()),
                   refusal_statuses={key: item["response"]["status"] for key, item in errors.items()})
    files = {"receipt.json": receipt, "example.json": dict(request=requests["H"], response=books["H"]),
             "refusals.json": errors}
    if not unexpected:
        evidence = {"books": books, "runs": {key: runs(request) for key, request in requests.items()},
                    "denominator_comparison": denominator_comparison(books)}
        bounds = bound_examples(requests["H"])
        files.update({"analysis.json": evidence, "bounds.json": bounds, "section.md": section(evidence, bounds)})
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    files = build(args.root)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, value in files.items():
        body = value if name.endswith(".md") else json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        (args.output / name).write_text(body, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
