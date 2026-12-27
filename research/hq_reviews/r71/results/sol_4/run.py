"""Детерминированная сверка ключей и ценовой арифметики R71"""

import csv
import json
import sys
from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from price_coverage import coverage
from rounding import rounding_analysis
from section import render_section
from synthetic import double_scaling, edge_cases, example


REVISION = "bd144384d1506ffce6287478e3f6e1db682e765a"
ROUND = Path("research/hq_reviews/r71")
MANIFEST = ROUND / "role.sha256"
PIN = "dc67538233f8e9d00734f54afb4b8a243322b597de8550a2dfe74663605b20ae"
LAYOUT = ("windows", "sessions", "marks", "closes", "execution", "conditional", "events")


def read_inputs(root):
    manifest = (root / MANIFEST).read_bytes()
    if sha256(manifest).hexdigest() != PIN:
        raise ValueError("Хеш описи входов расходится с ревизией выдачи")
    pins = {}
    for line in manifest.decode("utf-8").splitlines():
        content_hash, path = line.split(maxsplit=1)
        pins[path] = content_hash

    paths = {name: ROUND / "layout" / f"{name}.csv" for name in LAYOUT}
    paths["scale"] = ROUND / "factors/scale.csv"
    tables = {}
    used = {}
    for label, relative in paths.items():
        path = root / relative
        name = relative.as_posix()
        checksum = pins[name]
        if sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError(f"Хеш входа расходится с описью {name}")
        with path.open(encoding="utf-8", newline="") as stream:
            tables[label] = list(csv.DictReader(stream))
        used[name] = {"sha256": checksum, "rows": len(tables[label])}
    scale = tables.pop("scale")
    return tables, scale, {
        "input_revision": REVISION,
        "role_manifest_path": MANIFEST.as_posix(),
        "role_manifest_sha256": PIN,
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

    layout, scale, provenance = read_inputs(root)
    keys = coverage(layout)
    arithmetic = rounding_analysis(scale, layout)
    edges = edge_cases()
    repeats = double_scaling()
    section = render_section(keys, arithmetic, edges, repeats)
    output.mkdir(parents=True)
    for name, rows in {**keys["rows"], **arithmetic["rows"], "edge_cases.csv": edges,
                       "double_scaling.csv": repeats}.items():
        write_csv(output / name, rows)
    write_json(output / "inputs.json", provenance)
    write_json(output / "example.json", example())
    write_json(output / "status.json", {
        "keys": keys["summary"],
        "arithmetic": arithmetic["summary"],
        "price_fixture_scope": "SYNTHETIC_ONLY",
        "market_execution": "UNKNOWN",
        "market_price_run": "STOP",
        "annual_risk": "NOT_GRANTED",
    })
    (output / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
