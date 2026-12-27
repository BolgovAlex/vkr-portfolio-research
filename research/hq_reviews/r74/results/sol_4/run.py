"""Детерминированная статическая проверка ценового входа R74"""

import csv
import json
import sys
from argparse import ArgumentParser
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from pathlib import Path


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from calendar_projection import calendar_projection
from price_errors import price_errors
from section import render_section
from source_checks import SOURCE, SOURCE_PIN, synthetic_checks


REVISION = "8666133aded17469ccb5cfc4042db693983c1108"
HQ = Path("research/hq_reviews")
ROUND = HQ / "r74"
ROLES = ROUND / "role.sha256"
PRICE_DIR = HQ / "r72/prices"
LAYOUT = HQ / "r71/layout"
PIN = "8f2be563cd8200b507f5f409ab7ad7cf0327f84b08fdafd606edb4047597c18e"
LAYOUT_TABLES = ("windows", "sessions", "marks", "closes", "execution", "conditional")


def read_pinned(root, relative, checksum):
    payload = (root / relative).read_bytes()
    if sha256(payload).hexdigest() != checksum:
        raise ValueError(f"Хеш закрепленного входа расходится {relative}")
    return payload


def read_inputs(root):
    manifest = read_pinned(root, ROLES, PIN)
    pins = {}
    for line in manifest.decode("utf-8").splitlines():
        content_hash, path = line.split(maxsplit=1)
        pins[path] = content_hash

    files = {name: LAYOUT / f"{name}.csv" for name in LAYOUT_TABLES}
    files["prices"] = PRICE_DIR / "prices.csv"
    files["scale"] = HQ / "r71/factors/scale.csv"
    files["schedule"] = ROUND / "m04/calendar.csv"
    used = {}
    tables = {}
    for label, relative in files.items():
        name = relative.as_posix()
        checksum = pins[name]
        data = read_pinned(root, relative, checksum)
        with StringIO(data.decode("utf-8"), newline="") as stream:
            tables[label] = list(csv.DictReader(stream))
        used[name] = {"sha256": checksum, "rows": len(tables[label])}

    price_manifest = PRICE_DIR / "manifest.json"
    schedule_manifest = ROUND / "m04/inputs.json"
    projected = json.loads(read_pinned(root, price_manifest, pins[price_manifest.as_posix()]))
    schedule_inputs = json.loads(read_pinned(root, schedule_manifest, pins[schedule_manifest.as_posix()]))
    if projected["sha256"]["prices.csv"] != pins[(PRICE_DIR / "prices.csv").as_posix()]:
        raise ValueError("Ценовая таблица расходится с собственной описью")
    if schedule_inputs["calendar_sha256"] != pins[files["schedule"].as_posix()]:
        raise ValueError("Расписание расходится с собственной описью")
    for path, checksum in schedule_inputs["sha256"].items():
        if pins[(HQ / path).as_posix()] != checksum:
            raise ValueError(f"Опись расписания расходится с закрепленным входом {path}")
    if pins[SOURCE] != SOURCE_PIN:
        raise ValueError("В описи указан другой приемник исходных цен")
    return tables, schedule_inputs, {
        "input_revision": REVISION,
        "role_manifest_path": ROLES.as_posix(),
        "role_manifest_sha256": PIN,
        "checked_tables": used,
        "price_preparation": {
            "manifest_path": price_manifest.as_posix(),
            "manifest_sha256": pins[price_manifest.as_posix()],
            "source_revision": projected["base"],
            "admission": projected["admission"],
        },
        "schedule_manifest": {"path": schedule_manifest.as_posix(), "sha256": pins[schedule_manifest.as_posix()]},
        "synthetic_source_receiver": {"path": SOURCE, "sha256": SOURCE_PIN},
    }


def schedule_status(schedule, budget):
    if type(budget) is not int or budget != 0:
        raise ValueError("Расписанию выделен бюджет вне допуска R74")
    groups = defaultdict(list)
    for position, row in enumerate(schedule, 1):
        if int(row["slot"]) != position or row["authorization"] != "NOT_GRANTED":
            raise ValueError(f"Расход или неверный ключ места {position}")
        key = (row["regime"], row["model"], row["stage"])
        groups[key].append((int(row["window"]), int(row["transitions"])))
    expected = {(regime, model, stage) for regime in ("0", "1", "2") for model in ("H", "B", "M")
                for stage in ("prefix", "year")}
    if groups.keys() != expected:
        raise ValueError("Неполное расписание R74")
    for key, entries in groups.items():
        size, transitions = (2, 22) if key[-1] == "prefix" else (12, 252)
        if ([window for window, _ in entries] != list(range(1, size + 1))
                or sum(amount for _, amount in entries) != transitions):
            raise ValueError(f"Горизонт места расходится с расписанием {key}")
    return {
        "total_slots": len(schedule),
        "prefix_slots": sum(row["stage"] == "prefix" for row in schedule),
        "year_slots": sum(row["stage"] == "year" for row in schedule),
        "budget_granted": budget,
        "authorization": "NOT_GRANTED",
    }


def encode_exact(value):
    if not isinstance(value, Fraction):
        raise TypeError(f"Неподдерживаемый тип {type(value)}")
    if value.denominator == 1:
        return value.numerator
    return str(value)


def write_json(path, payload):
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=encode_exact)
    path.write_text(data + "\n", encoding="utf-8")


def write_csv(path, rows):
    if not rows:
        raise ValueError(f"Нет строк результата {path.name}")
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, output):
    if output.exists():
        raise FileExistsError("Для повтора укажите новый каталог")

    inputs, schedule_inputs, provenance = read_inputs(root)
    prices, scale = inputs.pop("prices"), inputs.pop("scale")
    schedule = schedule_status(inputs.pop("schedule"), schedule_inputs["budget_granted"])
    receiver = synthetic_checks(root / SOURCE)
    calendar = calendar_projection(prices, scale, inputs)
    errors = price_errors(prices, scale)
    section = render_section(receiver, calendar, errors, schedule)
    output.mkdir(parents=True)
    for name, rows in {**receiver["rows"], **calendar["rows"], **errors["rows"]}.items():
        if rows:
            write_csv(output / name, rows)
    write_json(output / "inputs.json", provenance)
    write_json(output / "example.json", receiver["example"])
    write_json(output / "status.json", {
        "synthetic_source_checks": receiver["summary"],
        "calendar_projection": calendar["summary"],
        "publication_schedule": schedule,
        "price_errors": errors["summary"],
        "market_execution": "UNKNOWN",
        "positions_and_operations": "STOP",
        "annual_m04_run": "NOT_GRANTED",
    })
    (output / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    arguments = parser.parse_args()
    run(arguments.root, arguments.output)
