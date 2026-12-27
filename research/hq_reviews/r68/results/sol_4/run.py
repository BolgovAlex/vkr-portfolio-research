"""Повтор Sol 4 на трех закрепленных таблицах R68"""

import csv
import json
import sys
from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


ROLE_DIRECTORY = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE_DIRECTORY))

from adapter import analyze
from section import render_section


INPUT_REVISION = "25d76b8e8e760ef5231ff916e05be01f41d5e37e"
ROUND = Path("research/hq_reviews/r68")
SOURCE_MANIFEST = ROUND / "role.sha256"
SOURCE_MANIFEST_SHA256 = "315760967cc655626c3038f94ddfa865996a47b51fc7bc96a8b6444f392b2bb4"
SOURCE_FILES = ("orders.csv", "accounts.csv", "batches.csv")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read_sources(repo):
    manifest = repo / SOURCE_MANIFEST
    if digest(manifest) != SOURCE_MANIFEST_SHA256:
        raise ValueError(f"Расходится хеш описи {SOURCE_MANIFEST}")
    expected = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        file_hash, relative = line.split(maxsplit=1)
        expected[relative] = file_hash

    tables = {}
    used_inputs = {}
    for name in SOURCE_FILES:
        relative = ROUND / "shared" / name
        path = repo / relative
        pin = expected[relative.as_posix()]
        if digest(path) != pin:
            raise ValueError(f"Расходится хеш входа {relative}")
        with path.open(encoding="utf-8", newline="") as stream:
            tables[name] = list(csv.DictReader(stream))
        used_inputs[relative.as_posix()] = {"sha256": pin, "rows": len(tables[name])}
    return tables, {
        "revision": INPUT_REVISION,
        "manifest_path": SOURCE_MANIFEST.as_posix(),
        "manifest_sha256": SOURCE_MANIFEST_SHA256,
        "tables": used_inputs,
    }


def encode_exact(value):
    if not isinstance(value, Fraction):
        raise TypeError(f"Тип значения не поддержан {type(value)}")
    if value.denominator == 1:
        return value.numerator
    return str(value)


def write_json(path, payload):
    payload = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=encode_exact)
    path.write_text(payload + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        if rows:
            fieldnames = tuple(rows[0])
            writer = csv.DictWriter(stream, fieldnames=fieldnames, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def run(repo, output):
    if output.exists():
        raise FileExistsError("Для повтора укажите новый каталог")
    tables, inputs = read_sources(repo)
    result = analyze(tables["orders.csv"], tables["accounts.csv"], tables["batches.csv"])
    section = render_section(result)
    output.mkdir(parents=True)
    for name, rows in result["rows"].items():
        write_csv(output / name, rows)
    write_json(output / "inputs.json", inputs)
    write_json(output / "status.json", result["summary"])
    (output / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.repo, args.output)
