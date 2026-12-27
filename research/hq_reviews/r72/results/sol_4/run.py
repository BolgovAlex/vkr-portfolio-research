"""Детерминированный расчет по выданным ценовым проекциям R72"""

import csv
import json
import sys
from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from pathlib import Path


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from delivery import audit_delivery, synthetic_examples
from motion import motion_analysis
from phase_audit import phase_audit
from section import render_section


INPUT_REVISION = "c2162facf06821a7fe9de02d1195776b2c275dd9"
HQ = Path("research/hq_reviews")
ROUND = HQ / "r72"
ROLES = ROUND / "role.sha256"
PRICE_DIR = ROUND / "prices"
LAYOUT = HQ / "r71/layout"
PIN = "64423c2571e08a415c9a814073ff3cb19a0d92117d181085342043f241ade909"
LAYOUT_TABLES = ("windows", "sessions", "marks", "closes", "execution", "conditional", "events")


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
    manifest_name = price_manifest.as_posix()
    pinned_prices = json.loads(read_pinned(root, price_manifest, pins[manifest_name]))
    if pinned_prices["sha256"]["prices.csv"] != pins[(PRICE_DIR / "prices.csv").as_posix()]:
        raise ValueError("Ценовая таблица расходится с собственной описью")
    prices = tables.pop("prices")
    scales = tables.pop("scale")
    counts = Counter(f"{row['phase']}/{row['status']}" for row in prices)
    if counts != pinned_prices["rows"]:
        raise ValueError("Покрытие ценовой таблицы расходится с описью")
    return prices, scales, tables, {
        "input_revision": INPUT_REVISION,
        "role_manifest_path": ROLES.as_posix(),
        "role_manifest_sha256": PIN,
        "price_preparation": {
            "manifest_path": manifest_name,
            "manifest_sha256": pins[manifest_name],
            "id": pinned_prices["id"],
            "base": pinned_prices["base"],
            "protocol": pinned_prices["protocol"],
            "admission": pinned_prices["admission"],
            "account_use": pinned_prices["account_use"],
        },
        "checked_files": used,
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

    prices, scales, layout, provenance = read_inputs(root)
    delivered = audit_delivery(prices, scales)
    phases = phase_audit(prices, scales, layout)
    motion = motion_analysis(prices, scales, layout)
    example, synthetic = synthetic_examples()
    section = render_section(delivered, phases, motion)
    output.mkdir(parents=True)
    for name, rows in {**delivered["rows"], **phases["rows"], **motion["rows"],
                       "synthetic_failures.csv": synthetic}.items():
        if rows:
            write_csv(output / name, rows)
    write_json(output / "inputs.json", provenance)
    write_json(output / "example.json", example)
    write_json(output / "status.json", {
        "delivery": delivered["summary"],
        "phases": phases["summary"],
        "motion": motion["summary"],
        "market_execution": "UNKNOWN",
        "positions_and_trading": "STOP",
        "account_use": "NOT_GRANTED",
    })
    (output / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
