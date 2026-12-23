"""Опись использованных входов на ревизии выдачи R30"""

import csv
from hashlib import sha256
import io
import json
from pathlib import Path


HQ = Path("research/hq_reviews")
R30, R29, R28, R27, R26, R25 = (HQ / f"r{n}" for n in (30, 29, 28, 27, 26, 25))
REVISION = "8e20be44892804ba2f83090d94415f5c01f4adf5"


def digest(raw):
    return sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def decode(raw):
    if not isinstance(raw, bytes):
        raise ValueError("document_bytes_required")
    value = json.loads(raw)
    if not isinstance(value, dict) or encode(value) != raw:
        raise ValueError("noncanonical_document")
    return value


class Pins:
    def __init__(self, root):
        self.root = Path(root).resolve()
        lock = json.loads(Path(__file__).with_name("input_pins.json").read_bytes())
        if (lock["assignment_commit"], lock["role"]) != (REVISION, "sol_2"):
            raise ValueError("wrong_input_manifest")
        self.files = lock["files"]

    def sha(self, path):
        return self.files[str(path)]["sha256"]

    def read(self, path):
        try:
            raw = (self.root / path).read_bytes()
        except OSError as error:
            raise ValueError(f"unavailable_input: {path}") from error
        if digest(raw) != self.sha(path):
            raise ValueError(f"input_hash_mismatch: {path}")
        return raw

    def table(self, path):
        return list(csv.DictReader(io.StringIO(self.read(path).decode("utf-8"), newline=""), strict=True))

    def modules(self):
        for path in self.files:
            if path.endswith(".py"):
                self.read(path)


def index(rows, *fields):
    result = {}
    for row in rows:
        key = tuple(row[name] for name in fields)
        if key in result:
            raise ValueError("duplicate_source_key")
        result[key] = row
    return result
