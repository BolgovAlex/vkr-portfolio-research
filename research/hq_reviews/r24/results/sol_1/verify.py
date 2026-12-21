"""Проверка закрепленных входов, формы результата и точного повтора"""

import argparse
import csv
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys


MANIFEST_SHA = "72d6bd1e06137c0999fea37f64714edde7b5ba0fb5fd6cd8989344e31bfc1ad0"
PUBLIC = ("controls.csv", "local.csv", "witness_fills.csv", "zero_control.csv", "stops.csv", "report.json")
KEY = ("execution", "security_id", "side")
CONTROL_COLUMNS = (*KEY, "model", "radius", "mode", "qty", "capacity", "filled", "walk_usd", "gross_usd", "fee_usd")
LOCAL_KEY = (*KEY, "pair", "radius", "mode")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def manifest():
    raw = Path(__file__).with_name("manifest.json").read_bytes()
    require(sha256(raw).hexdigest() == MANIFEST_SHA, "изменен замороженный манифест")
    return json.loads(raw)


def inputs(root):
    source = manifest()
    for path, digest_value in source["source_sha256"].items():
        require(digest(root / path) == digest_value, f"{path}: SHA-256")
    print("PASS 3 prepared inputs, 9 archive sources and shared files SHA-256")


def table(path, keys, count, columns=None):
    seen = set()
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file, strict=True)
        header = tuple(reader.fieldnames or ())
        require(len(header) == len(set(header)) and set(keys) <= set(header), f"{path.name}: заголовок")
        if columns is not None:
            require(header == columns, f"{path.name}: порядок полей")
        rows = []
        for row in reader:
            key = tuple(row[name] for name in keys)
            require(None not in row and None not in row.values() and all(key) and key not in seen,
                    f"{path.name} {key}: форма или повтор ключа")
            seen.add(key)
            rows.append(row)
    require(len(seen) == count, f"{path.name}: ожидалось {count}, получено {len(seen)}")
    return rows, seen


def outputs(directory, published):
    frozen = manifest()
    counts = frozen["control"]
    report = json.loads((directory / "report.json").read_bytes())
    require(report["status"] == "PASS", "неполный выпуск")
    require(report["output_sha256"].keys() == set(PUBLIC[:-1]), "состав файлов")
    for name in PUBLIC[:-1]:
        require(digest(directory / name) == report["output_sha256"][name], f"{name}: SHA-256")

    controls, keys = table(directory / "controls.csv", CONTROL_COLUMNS[:6], counts["controls"], CONTROL_COLUMNS)
    require([tuple(row[column] for column in CONTROL_COLUMNS[:6]) for row in controls] == sorted(keys),
            "порядок controls.csv")
    for row in controls:
        q, k, raw = (int(row[name]) for name in ("filled", "capacity", "qty"))
        require(0 <= q == min(k, raw) and raw > 0, f"{row['security_id']}: контроль количества")
        require(F(row["fee_usd"]) == F(row["gross_usd"]) * F(frozen["rate"]),
                f"{row['security_id']}: контроль комиссии")
    local, local_keys = table(directory / "local.csv", LOCAL_KEY, counts["local_bounds"])
    context = {(row["execution"], row["security_id"], row["side"]) for row in local}
    require(len(context) == counts["liquidity_keys"], "число ключей ликвидности")
    require(all(F(row["lower_bp"]) <= F(row["upper_bp"]) for row in local), "порядок краев")
    _, witness_keys = table(directory / "witness_fills.csv", (*LOCAL_KEY, "edge", "model"), counts["witness_fills"])
    require(witness_keys == {(*key, edge, model) for key in local_keys for edge in ("lower", "upper")
                            for model in frozen["models"]}, "состав трех общих исполнений на край")
    accounts, _ = table(directory / "zero_control.csv", ("model", "signal", "execution"), counts["accounts"])
    require(all(F(row["computed_nav_usd"]) == F(row["archive_nav_usd"]) for row in accounts), "нулевой NAV")
    table(directory / "stops.csv", ("signal", "key", "status"), 0)
    print("PASS 670 controls, 960 local bounds, 5760 witness fills, 6 archive NAV")
    if published is not None:
        require({file.name for file in published.iterdir()} == set(PUBLIC), "состав публикуемого выхода")
        for name in PUBLIC:
            require((directory / name).read_bytes() == (published / name).read_bytes(), f"{name}: повтор отличается")
        print("PASS 6 published files byte-identical")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    inputs_parser = subs.add_parser("inputs")
    inputs_parser.add_argument("root", type=Path)
    outputs_parser = subs.add_parser("outputs")
    outputs_parser.add_argument("directory", type=Path)
    outputs_parser.add_argument("--published", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "inputs":
            inputs(args.root)
        else:
            outputs(args.directory, args.published)
    except (OSError, ValueError, ZeroDivisionError, KeyError, csv.Error) as err:
        print(f"STOP: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
