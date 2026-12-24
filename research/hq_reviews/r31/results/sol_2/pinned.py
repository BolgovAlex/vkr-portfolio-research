"""Опись входов участка Sol 2 на ревизии выдачи R31"""

import csv
import io
import json
from pathlib import Path

from research.hq_reviews.r30.results.sol_2.pinned import digest, index


HQ = Path("research/hq_reviews")
R25, R27, R29, R30, R31 = (HQ / f"r{n}" for n in (25, 27, 29, 30, 31))
REVISION = "85895bc2ed477f5549b924f09e02a9eda8f6a2f4"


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
        return list(csv.DictReader(io.StringIO(self.read(path).decode("utf-8"), newline=""), strict=True))

    def verify_dependencies(self):
        for path in self.files:
            if path.endswith(".py") or path.endswith("input_pins.json"):
                self.read(path)
