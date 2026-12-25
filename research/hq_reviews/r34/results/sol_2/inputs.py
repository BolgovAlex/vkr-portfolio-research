"""Чтение входов на закрепленной ревизии."""

import csv
from functools import lru_cache
from hashlib import sha256
import io
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
HQ = Path("research/hq_reviews")
R34 = HQ / "r34" / "inputs"
SIGNAL = "2020-02-28"
MODELS = ("H", "B", "M")


@lru_cache(maxsize=1)
def pins():
    return json.loads(Path(__file__).with_name("input_pins.json").read_bytes())


def digest(data):
    return sha256(data).hexdigest()


def read(path):
    name = Path(path).as_posix()
    raw = (ROOT / name).read_bytes()
    if digest(raw) != pins()["files"][name]:
        raise ValueError(f"input_hash_mismatch: {name}")
    return raw


def verify():
    for path in pins()["files"]:
        read(path)


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"), newline="")))


def rows(path):
    return csv_rows(read(path))


def one(records, **key):
    matches = [row for row in records if all(row[field] == value for field, value in key.items())]
    if len(matches) != 1:
        raise ValueError(f"input_key_not_unique: {key}")
    return matches[0]
