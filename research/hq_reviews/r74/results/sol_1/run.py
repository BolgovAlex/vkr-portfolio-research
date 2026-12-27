"""Проверить предпосылки решения R74 без открытия календаря"""

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path
from typing import Any

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))  # Локальные модули для запуска с -I

from chapter import section
from examples import SOURCE, open_r58, synthesized_examples, weights
from layout import Issue, inspect_marks, require, slot_checks, windows_by_signal


REVIEWS = Path("research/hq_reviews")
R71, R72, R74 = (REVIEWS / name for name in ("r71", "r72", "r74"))
BASE = "8666133aded17469ccb5cfc4042db693983c1108"
PRICE_FILE = R72 / "prices/prices.csv"
CALENDAR = R74 / "m04/calendar.csv"


def verify_inputs(root: Path) -> dict[str, str]:
    checked = {}
    for line in (ROLE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, key = line.split(maxsplit=1)
        path = root / key
        require(path.is_file(), key, "закрепленный файл отсутствует", "UNKNOWN")
        observed = hashlib.sha256(path.read_bytes()).hexdigest()
        require(expected == observed, key, "SHA-256 отличается от закрепленной версии")
        checked[key] = observed
    return checked


def read_csv(root, relative, phase=None):
    with (root / relative).open(encoding="utf-8", newline="") as stream:
        return [row for row in csv.DictReader(stream) if phase is None or row["phase"] == phase]


def read_json(root, relative):
    return json.loads((root / relative).read_text(encoding="utf-8"))


def check_public_inputs(root, checked):
    metadata = read_json(root, R74 / "m04/inputs.json")
    require(metadata["project"] == "US_2020_M04_JOINT_01" and metadata["calendar_sha256"] == checked[str(CALENDAR)]
            and type(metadata["budget_granted"]) is int and metadata["budget_granted"] == 0,
            "m04/inputs.json", "календарь или закрытый бюджет расходится")
    for key, expected in metadata["sha256"].items():
        key_in_repo = str(REVIEWS / key)
        require(checked.get(key_in_repo) == expected, key_in_repo, "хеш в описи М04 расходится")
    prices = read_json(root, R72 / "prices/manifest.json")
    require(prices["sha256"]["prices.csv"] == checked[str(PRICE_FILE)] and prices["account_use"] == "NOT_GRANTED"
            and prices["account_runs"] == 0, "R72/prices/manifest.json", "опись или допуск цен расходится")
    return prices


def calculate(root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    receipt: dict[str, Any] = dict(
        role="sol_1", base_revision=BASE, scope="US_M04_STATIC_PREPARATION",
        calendar_authorization="NOT_GRANTED", market_path_status="STOP",
        own_market_states="UNKNOWN", annual_result="UNKNOWN", solver_calls=0, trade_paths=0, market_states_read=0,
    )
    try:
        checked = verify_inputs(root)
        receipt["inputs_sha256"] = checked
        price_metadata = check_public_inputs(root, checked)
        layout = {name: read_csv(root, R71 / "layout" / f"{name}.csv") for name in ("marks", "sessions", "universe", "windows")}
        windows = windows_by_signal(layout["windows"], layout["sessions"])
        marks, signals = inspect_marks(windows, layout["universe"], layout["marks"], read_csv(root, PRICE_FILE, "signal"))
        slots = slot_checks(read_csv(root, CALENDAR), windows, signals)
        example, cases, evidence = synthesized_examples(open_r58(root))
        weight_rows = weights()
    except Issue as error:
        return dict(receipt, status=error.status, issues=[dict(key=error.key, reason=str(error))]), {}
    receipt.update(
        status="OK", issues=[], price_source_revision=price_metadata["base"], price_admission_revision=price_metadata["admission"],
        reference_r58_sha256=checked[SOURCE], slots=len(slots), slots_by_stage=dict(Counter(row["stage"] for row in slots)),
        signals=len(signals), transitions=sum(map(len, windows.values())), marks=len(marks),
        active_mark_keys=sum(row["active"] for row in marks), first_entries=sum(row["first_entry_count"] for row in signals.values()),
        reentry_events=sum(row["reentry_count"] for row in signals.values()),
        unknown_always_keys=sum(row["missing_dependency"] == "ALWAYS" for row in marks),
        unknown_if_held_keys=sum(row["missing_dependency"] == "IF_HELD" for row in marks),
        synthetic_cases=len(evidence),
    )
    return receipt, dict(
        slots=slots, signals=list(signals.values()), mark_keys=marks, synthetic=evidence, weights=weight_rows,
        example=example, examples=dict(scope="SYNTHETIC_ONLY", cases=cases),
    )


def scalar(value):
    return str(value) if isinstance(value, Fraction) else value


def write(destination: Path, receipt, output):
    destination.mkdir(parents=True, exist_ok=False)
    for name in ("slots", "signals", "mark_keys", "synthetic", "weights"):
        if rows := output.get(name):
            with (destination / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows({key: scalar(value) for key, value in row.items()} for row in rows)
    objects = {"receipt": receipt, **{name: output[name] for name in ("example", "examples") if name in output}}
    for name, value in objects.items():
        (destination / f"{name}.json").write_text(
            json.dumps(value, default=scalar, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    (destination / "section.md").write_text(section(receipt, output), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    receipt, output = calculate(args.root)
    write(args.destination, receipt, output)
    return 0 if receipt["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
