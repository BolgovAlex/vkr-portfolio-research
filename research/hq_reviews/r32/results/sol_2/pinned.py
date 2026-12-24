"""Опись входов участка Sol 2 на ревизии выдачи R32"""

import csv
import io
import json
from pathlib import Path

from research.hq_reviews.r30.results.sol_2.pinned import digest, index


HQ = Path("research/hq_reviews")
R29, R30, R31, R32 = (HQ / f"r{n}" for n in (29, 30, 31, 32))
REVISION = "5c626c466e3c95f926b72c2445ac7e75160fbf39"
DAY_MANIFEST = R32 / "source_days.csv"
DAY_MANIFEST_SHA256 = "42409eeb182286f75e16ae873ee6438e0e73b10e2b0fb550a5f613c44accf45c"


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"), newline=""), strict=True))


def days(root):
    raw = (root / DAY_MANIFEST).read_bytes()
    if digest(raw) != DAY_MANIFEST_SHA256:
        raise ValueError("source_day_manifest_sha256_mismatch")
    rows = index(csv_rows(raw), "signal", "date")
    if len(rows) != 35 or sum(r["example"] == "SHORT" for r in rows.values()) != 22:
        raise ValueError("wrong_day_manifest_coverage")
    return rows


class Pins:
    def __init__(self, root):
        self.root = Path(root).resolve()
        lock = json.loads(Path(__file__).with_name("input_pins.json").read_bytes())
        if (lock["assignment_commit"], lock["role"]) != (REVISION, "sol_2"):
            raise ValueError("wrong_input_manifest")
        self.files = lock["files"]

    def read(self, path):
        try:
            data = (self.root / path).read_bytes()
        except OSError as error:
            raise ValueError(f"unavailable_input: {path}") from error
        if digest(data) != self.files[str(path)]["sha256"]:
            raise ValueError(f"input_hash_mismatch: {path}")
        return data

    def table(self, path):
        return csv_rows(self.read(path))

    def verify_modules(self):
        for path in self.files:
            if path.endswith(".py") or path.endswith("input_pins.json"):
                self.read(path)
