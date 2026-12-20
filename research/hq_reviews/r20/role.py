"""Подготовить входы одной роли либо проверить ее CSV после запуска"""
import argparse
import csv
import hashlib
import json
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRADE = ("model", "signal", "execution", "security_id")
ISSUE = ("model", "signal", "security_id")
# Входы, проверяемый выход, ключ, нечисловые поля вне ключа
ROLES = {
    "terra_a": ("archive_orders archive_fills", "cost", TRADE, ()),
    "terra_b": ("calendar rights overnight", "events",
                ("model", "date", "security_id", "type", "origin"), ()),
    "sol_1": ("instruments balances expected_targets", "orders", ISSUE, ()),
    "sol_2": ("calendar marks archive_fills expected_cost expected_events", "daily",
              ("book", "date"), ()),
    "astra": ("instruments balances kelly_evidence markowitz_evidence m_certificates",
              "targets", ISSUE, ("rule_status",)),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verified(file, sha):
    raw = file.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == sha, file.name)
    return raw


def table(file, keys, labels):
    rows = {}
    with file.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader)
        require(len(set(header)) == len(header), "повтор поля")
        for record in reader:
            require(len(record) == len(header), "число полей")
            row = dict(zip(header, record))
            key = tuple(row.pop(k) for k in keys)
            require(key not in rows, ("дубль", key))
            rows[key] = {k: v if k in labels or not v else Fraction(v) for k,v in row.items()}
    return header, rows


def compare(expected, actual, keys, labels):
    header, reference = table(expected, keys, labels)
    fields, result = table(actual, keys, labels)
    require(fields == header, "заголовок")
    require(result.keys() == reference.keys(), ("состав", next(iter(result.keys() ^ reference.keys()), "")))
    for key in reference:
        require(reference[key] == result[key], ("значение", key))
    print("PASS", actual.name, len(result))


def run(action, role, directory):
    with (HERE/"prefix_files.csv").open(encoding="utf-8") as f:
        hashes = {r["path"]:r["sha256"] for r in csv.DictReader(f)}
    names, output, keys, labels = ROLES[role]
    if action == "check":
        name = "expected_"+output+".csv"
        reference = HERE/"prefix"/name
        verified(reference, hashes[name])
        compare(reference, directory/name, keys, labels)
        return
    inputs = {}
    for stem in names.split():
        name = stem + (".json" if stem == "m_certificates" else ".csv")
        inputs[name] = verified(HERE/"prefix"/name, hashes[name])
    if role == "astra":
        sources = json.loads((HERE/"prefix_inputs.json").read_bytes())["sha256"]
        for name, sha in sources.items():
            if name.startswith("S09_M4/certificates/"):
                inputs[Path(name).name] = verified(HERE.parents[2]/name, sha)
        require(len(inputs) == 9, "сертификаты")
    directory.mkdir()
    for name, raw in inputs.items():
        (directory/name).write_bytes(raw)
    print("INPUT", role, len(inputs))


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("action", choices=("prepare","check"))
    cli.add_argument("role", choices=ROLES)
    cli.add_argument("directory", type=Path)
    args = cli.parse_args()
    run(args.action, args.role, args.directory)
