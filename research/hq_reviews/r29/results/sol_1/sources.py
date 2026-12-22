"""Описи и общие поля передачи Sol 1"""

import csv
from hashlib import sha256
import importlib
from io import StringIO
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
R25, R26, R27, R28, R29 = (f"{HQ}/{name}" for name in ("r25", "r26", "r27", "r28", "r29"))
PILOT = f"{R25}/pilot/nominal"
PRIOR = f"{R28}/results/sol_1/binding.py"
DECISION = f"{R26}/results/sol_1/decision.py"
INTAKE = f"{R26}/results/astra/intake.py"
SLOTS = f"{R29}/inputs/slots.csv"
MANIFEST_SHA = "eefa7044a9fcf8e21482300b7bfd2979ab99a11b54bf04285168711258844bc2"

BOOK = ("model", "signal")
ISSUE = (*BOOK, "security_id")
PACKAGE = (*BOOK, "execution")
ORDERS = (*PACKAGE, "security_id", "held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
PACKETS = (*PACKAGE, "order_count", "orders_sha256")
TARGETS = (*ISSUE, "rule_status", "target_shares")


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        self.status = status
        self.key = tuple(key)
        super().__init__(reason)


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise Refusal(status, key, reason)


def digest(raw):
    return sha256(raw).hexdigest()


def verify(raw, expected, key, label):
    require(raw is not None and expected, key, f"нет независимой описи: {label}", "UNKNOWN")
    require(type(raw) is bytes and type(expected) is str and digest(raw) == expected,
            key, f"SHA-256 отличается от закрепленного: {label}")


def rows(raw, fields=None):
    reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    names = tuple(reader.fieldnames or ())
    require(names and len(set(names)) == len(names) and all(names), ("CSV",), "неверные имена полей")
    require(fields is None or names == tuple(fields), ("CSV",), "другая схема CSV")
    result = list(reader)
    require(all(None not in row and None not in row.values() for row in result),
            ("CSV",), "неполная или лишняя колонка")
    return result


def table(records, fields):
    buf = StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return buf.getvalue().encode("utf-8")


class Sources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        raw = (HERE / "manifest.json").read_bytes()
        verify(raw, MANIFEST_SHA, ("manifest.json",), "опись Sol 1")
        self.manifest = json.loads(raw)

    def read(self, name):
        raw_path = self.root / name
        expected = self.manifest["sha256"].get(name)
        require(expected is not None, (name,), "файл вне описи Sol 1")
        require(raw_path.is_file(), (name,), "закрепленный файл отсутствует", "UNKNOWN")
        require(not raw_path.is_symlink(), (name,), "вместо закрепленного файла передана ссылка")
        raw = raw_path.read_bytes()
        verify(raw, expected, (name,), name)
        return raw

    def module(self, name, *, local_imports=False):
        expected = self.read(name)
        path = self.root / name
        before = sys.path[:]
        try:
            sys.path.insert(0, str(self.root))
            if local_imports:
                sys.path.insert(0, str(path.parent))
            module = importlib.import_module(".".join(Path(name).with_suffix("").parts))
        finally:
            sys.path[:] = before
        require(Path(module.__file__).resolve().read_bytes() == expected, (name,), "загружена другая версия")
        return module

    def prior(self):
        manifest = self.read(f"{R28}/results/sol_1/manifest.json")
        binding = self.module(PRIOR)
        require(digest(manifest) == binding.MANIFEST_SHA, (PRIOR,), "загружена другая опись R28")
        return binding, binding.Sources(self.root)

    def slots(self):
        return rows(self.read(SLOTS))
