"""Статическая сверка ценовых срезов и совместной границы кассы и лимита"""

import csv
import json
import sys
from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from adapter import ROW_LOCKS_SHA256, SLICES_SHA256, load_module, read_pin, row_locks, validate
from cash import cash_analysis
from section import render_section


INPUT_REVISION = "126d30812db1de4948be44498aca8fe1b5fd90ee"
HQ = Path("research/hq_reviews")
ROUND = HQ / "r69"
ARCHIVE = HQ / "r68"
KIT_PIN = "c4878d7539ce2280fdb87b210eb7e2ef56c5c476600c7cd96adf4223f35a04d7"
ARCHIVE_PIN = "315760967cc655626c3038f94ddfa865996a47b51fc7bc96a8b6444f392b2bb4"
ARCHIVE_FILES = ("orders.csv", "batches.csv", "accounts.csv")


def sha_file(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_file(root, relative, checksum):
    file = root / relative
    if sha_file(file) != checksum:
        raise ValueError(f"Хеш закрепленного файла расходится {relative}")
    return file


def read_checksums(root, relative, checksum):
    file = verify_file(root, relative, checksum)
    result = {}
    for line in file.read_text(encoding="utf-8").splitlines():
        content_hash, path = line.split(maxsplit=1)
        result[path] = content_hash
    return result


def read_archived_tables(root):
    checksums = read_checksums(root, ARCHIVE / "role.sha256", ARCHIVE_PIN)
    archived = []
    used = {}
    for name in ARCHIVE_FILES:
        relative = ARCHIVE / "shared" / name
        checksum = checksums[relative.as_posix()]
        file = verify_file(root, relative, checksum)
        with file.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        archived.append(rows)
        used[relative.as_posix()] = {"sha256": checksum, "rows": len(rows)}
    return archived, used


def check_slices(root):
    checksums = read_checksums(root, ROUND / "kit.sha256", KIT_PIN)
    feed_path = ROUND / "feed.py"
    feed_pin = checksums[feed_path.as_posix()]
    feed = load_module("r69_sol4_source", verify_file(root, feed_path, feed_pin))
    slices = read_pin(root / ROUND / "slices.json", SLICES_SHA256)
    locked = read_pin(ROLE / "price_rows.json", ROW_LOCKS_SHA256)
    tracked_sources = {(feed.RAW / feed.SOURCES[name]).relative_to(root).as_posix()
                       for name in ("windows", "days", "prices", "deals", "settlement")}
    price_inputs = {name: slices["sources"][name] for name in sorted(tracked_sources)}
    proof = []
    for path in ("nominal", "zero"):
        source = feed.Feed(path)
        if {name: source.sources.get(name) for name in price_inputs} != price_inputs:
            raise ValueError(f"Входы ценового источника расходятся с описью {path}")
        for day, case in slices["cases"].items():
            signal = case["signal"]
            _, prices, pair = source.inputs(signal, day)
            expected = slices["sessions"][day]
            price_hash, pair_hash = feed.digest(prices), feed.digest(pair)
            if (price_hash, pair_hash) != (expected["prices"], expected["pair"]):
                raise ValueError(f"Срез расходится с описью {path}/{signal}/{day}")
            if row_locks(prices) != locked[day]:
                raise ValueError(f"Ключи строк расходятся с описью {path}/{signal}/{day}")
            verdict = validate(prices, pair)
            if verdict != {"status": "OK"}:
                raise ValueError(f"Исходный срез не принят {path}/{signal}/{day} {verdict}")
            proof.append({
                "path": path, "signal": signal, "date": day, "security_id": case["security_id"],
                "closes": len(prices["closes"]), "execution": len(prices["execution"]),
                "settlement": len(prices["settlement"]), "prices_sha256": price_hash,
                "pair_sha256": pair_hash, "validation": verdict["status"],
                "market_control": slices["status"],
            })
    return proof, price_inputs, feed_pin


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
    root = root.resolve()
    archived, used = read_archived_tables(root)
    result = cash_analysis(*archived)
    checked, price_inputs, feed_pin = check_slices(root)
    output.mkdir(parents=True)
    for name, rows in result["rows"].items():
        write_csv(output / name, rows)
    write_csv(output / "slice_checks.csv", checked)
    write_json(output / "inputs.json", {
        "revision": INPUT_REVISION,
        "manifest_sha256": {
            (ROUND / "kit.sha256").as_posix(): KIT_PIN,
            (ROUND / "slices.json").as_posix(): SLICES_SHA256,
            (ARCHIVE / "role.sha256").as_posix(): ARCHIVE_PIN,
            (ROUND / "results/sol_4/price_rows.json").as_posix(): ROW_LOCKS_SHA256,
        },
        "feed": {"path": (ROUND / "feed.py").as_posix(), "sha256": feed_pin},
        "archived_tables": used,
        "feed_price_inputs": price_inputs,
    })
    write_json(output / "status.json", {
        **result["summary"],
        "price_slice_validation": "OK",
        "validated_slices": len(checked),
        "market_control_ec": "NOT_GRANTED",
        "market_preparation_and_trading": "STOP",
    })
    (output / "section.md").write_text(render_section(result, checked), encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parameters = parser.parse_args()
    run(parameters.root, parameters.output)
