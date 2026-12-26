"""Подготовка только закрепленных входов inventory"""

import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = "85a38b107b2eba2fea62cbff3679c4431ed77dd6"
HQ = "research/hq_reviews"
R49 = f"{HQ}/r49/inputs"
KIT = f"{R49}/kit.csv"
HANDOFF = f"{R49}/handoff.sha256"
SEED = f"{R49}/seed.json"
TAPE = f"{R49}/tape.json"
EXAMPLES = f"{R49}/examples.json"
PACKETS = f"{HQ}/r45/results/sol_1/output/packets.csv"
FILES = (KIT, HANDOFF, SEED, TAPE, EXAMPLES, PACKETS)
SCOPE = "SYNTHETIC_ONLY"
MODELS = ("H", "B", "M")
CASES = ("MARK", "TOUCH", "NONE", "BUY_ONLY", "SELL_ONLY")
TIMES = tuple(range(5))
CALENDARS = {"REGULAR": [1, 2], "GAP": [2, 3]}
SOURCE_KEYS = ("account_sha256", "queue_sha256", "targets_sha256")


def expect(ok, message, key=()):
    if not ok:
        raise ValueError(f"{message} {' '.join(map(str, key))}".rstrip())


def csv_rows(raw, fields=None):
    reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    names = tuple(reader.fieldnames or ())
    expect(names and len(set(names)) == len(names) and all(names), "неверный заголовок CSV")
    expect(fields is None or names == tuple(fields), "другая схема CSV")
    records = list(reader)
    expect(all(None not in row and None not in row.values() for row in records), "неполная или лишняя колонка")
    return records


def csv_bytes(records, fields):
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return stream.getvalue().encode("utf-8")


def index(records, *fields):
    result = {}
    for row in records:
        key = tuple(row[name] for name in fields)
        expect(key not in result, "повтор ключа", key)
        result[key] = row
    return result


def verified(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    expect(manifest["revision"] == BASE and set(hashes) == set(FILES), "STOP другая ревизия или состав описи Sol 1")
    raw = {}
    for name in hashes:
        path = root / name
        if not path.is_file():
            raise FileNotFoundError(f"UNKNOWN отсутствует закрепленный вход {name}")
        expect(path.resolve() == path, "STOP закрепленный вход заменен ссылкой", (name,))
        data = path.read_bytes()
        expect(sha256(data).hexdigest() == hashes[name], "STOP отличается SHA-256", (name,))
        raw[name] = data
    kit = index(csv_rows(raw[KIT], ("path", "sha256")), "path")
    expect(len(kit) == 7 and kit.get((PACKETS,), {}).get("sha256") == hashes[PACKETS],
           "отличается опись семи прежних файлов")
    handoff = {}
    for line in raw[HANDOFF].decode().splitlines():
        digest, name = line.split("  ", 1)
        expect(name not in handoff, "повтор в хешах передачи", (name,))
        handoff[name] = digest
    for name in (KIT, SEED, TAPE, EXAMPLES):
        expect(handoff.get(name) == hashes[name], "отличается хеш передачи R49", (name,))
    return raw


def load(root):
    raw = verified(root)
    seed, tape, examples = (json.loads(raw[name]) for name in (SEED, TAPE, EXAMPLES))
    expect(seed["scope"] == SCOPE and seed["submission"] == "STOP" and
           seed["settlement_days"] == CALENDARS and seed["books"].keys() == set(MODELS),
           "отличается начальный режим или состав книг")
    expect(tape.keys() == examples.keys() == set(CASES), "отличается состав пяти ценовых случаев")
    for case in CASES:
        expect(len(tape[case]) == len(TIMES) and examples[case].keys() == set(MODELS),
               "UNKNOWN неполный набор дней или книг", (case,))
        for t, day in enumerate(tape[case]):
            expect((day["scope"], day["case"], day["t"]) == (SCOPE, case, t),
                   "другой ключ искусственного дня", (case, t))

    packets = index(csv_rows(raw[PACKETS]), "model", "security_id")
    expected = {(model, sid) for model, book in seed["books"].items() for sid in book["positions"]}
    expect(len(expected) == 59 and packets.keys() == expected, "отличаются ключи 59 решений")
    targets = {model: {} for model in MODELS}
    for (model, sid), row in packets.items():
        book = seed["books"][model]
        position = book["positions"][sid]
        limit = int(row["limit_cents"]) if row["limit_cents"] != "NOT_APPLICABLE" else None
        expect(all(row[field] == book["source"][field] for field in SOURCE_KEYS) and
               row["signal"] == "2020-02-28" and row["submission"] == "STOP" and
               (int(row["held"]), int(row["change"]), limit, row["required_exit"] == "YES") ==
               (position["held"], position["change"], position["limit_cents"], position["exit"]),
               "отличается исходная версия, заявка или обязательный выход", (model, sid))
        target = int(row["target"])
        change = position["change"]
        requested = target - position["held"]
        expect(target >= 0 and ((0 <= change <= requested) if requested > 0 else change == requested),
               "отличается количество после кассового ограничения", (model, sid))
        targets[model][sid] = target
    return seed, tape, examples, targets
