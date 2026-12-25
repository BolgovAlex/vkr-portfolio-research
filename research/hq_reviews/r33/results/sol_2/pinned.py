"""Опись использованных входов на ревизии выдачи R33"""

import csv
import io
import json
from pathlib import Path

from research.hq_reviews.r30.results.sol_2.pinned import digest, index


HQ = Path("research/hq_reviews")
R30, R31, R32, R33 = (HQ / f"r{n}" for n in (30, 31, 32, 33))
REVISION = "3ed205aa48f84e8495ceff3a09f543432a9ae0b5"
FEBRUARY = R33 / "inputs/february.csv"
BALANCES = R33 / "inputs/balances.csv"
SIGNAL, FIRST, LAST = "2020-01-31", "2020-02-03", "2020-02-28"
SLOTS = {"H": "4", "B": "5", "M": "6"}
DAY_SHA256 = "78b4089328dd588e8ed597973db359abcb3c45b0c84fd6e9f9cfb67acc190351"
BALANCES_SHA256 = "7fd66a45902306edbd6d26b5f2b06910022d579d4c927560327bdcfa8af011e4"


class Pins:
    def __init__(self, root):
        self.root = Path(root).resolve()
        lock = json.loads(Path(__file__).with_name("input_pins.json").read_bytes())
        if (lock["assignment_commit"], lock["role"]) != (REVISION, "sol_2"):
            raise ValueError("wrong_input_manifest")
        self.files = lock["files"]

    def read(self, path, *, authoritative_sha256=None):
        try:
            data = (self.root / path).read_bytes()
        except OSError as error:
            raise ValueError(f"unavailable_input: {path}") from error
        expected = self.files[str(path)]["sha256"]
        if digest(data) != expected or authoritative_sha256 is not None and expected != authoritative_sha256:
            raise ValueError(f"input_hash_mismatch: {path}")
        return data

    def table(self, path, *, authoritative_sha256=None):
        data = self.read(path, authoritative_sha256=authoritative_sha256)
        return list(csv.DictReader(io.StringIO(data.decode("utf-8"), newline=""), strict=True))

    def modules(self):
        for path in self.files:
            if path.endswith(".py") or path.endswith("input_pins.json"):
                self.read(path)


def schedule(pins):
    rows = pins.table(FEBRUARY, authoritative_sha256=DAY_SHA256)
    if (len(rows) != 19 or rows[0]["date"] != FIRST or rows[-1]["date"] != LAST
            or sum(int(r["source_records"]) for r in rows) != 7
            or any(r["signal"] != SIGNAL or r["authorization"] != "NOT_GRANTED" or r["prices"] != "22"
                   or r["role"] != ("OPENING_ONLY" if r["date"] == FIRST else "FIXED_HOLDINGS") for r in rows)):
        raise ValueError("wrong_february_manifest_coverage")
    return index(rows, "date")


def opening_receipts(pins):
    rows = [r for r in pins.table(BALANCES, authoritative_sha256=BALANCES_SHA256) if r["signal"] == SIGNAL]
    if len(rows) != 3 or {r["model"]: r["slot"] for r in rows} != SLOTS or any(r["through"] != FIRST for r in rows):
        raise ValueError("wrong_opening_balance_scope")
    return index(rows, "model")
