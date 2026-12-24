"""Закрепленные источники Sol 1 R32"""

from functools import cached_property
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import re


HQ = "research/hq_reviews"
R32 = f"{HQ}/r32"
R31_SOL = f"{HQ}/r31/results/sol_1"
R31_ASTRA = f"{HQ}/r31/results/astra"
PILOT = f"{HQ}/r25/pilot/nominal"
SLOT_KEY = ("path", "model", "signal", "slot")
MANIFEST = Path(__file__).with_name("manifest.json")
MANIFEST_SHA = "70c6979aff12d737bfbe663554844ad82b9eba907a84ae6b01983344b8181dbf"
HEX = re.compile("[0-9a-f]{64}")


class Refusal(ValueError):
    def __init__(self, status, key, reason, last_accepted_date=""):
        self.status = status
        self.key = tuple(key)
        self.last_accepted_date = last_accepted_date
        super().__init__(reason)


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise Refusal(status, key, reason)


def digest(raw):
    return sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha_field(value, key, label):
    require(value is not None and value != "", key, f"нет SHA-256 {label}", "UNKNOWN")
    require(type(value) is str and HEX.fullmatch(value), key, f"неверная запись SHA-256 {label}")


def verify(raw, expected, key, label):
    sha_field(expected, key, label)
    require(raw is not None, key, f"нет байтов {label}", "UNKNOWN")
    require(type(raw) is bytes and digest(raw) == expected, key, f"SHA-256 отличается для {label}")


class Inputs:
    def __init__(self, root):
        self.root = Path(root).resolve()
        raw = MANIFEST.read_bytes()
        verify(raw, MANIFEST_SHA, ("manifest",), "описи R32 Sol 1")
        self.notes = json.loads(raw)

    def read(self, name):
        path = self.root / name
        expected = self.notes["sha256"].get(name)
        require(expected is not None, (name,), "файл вне описи R32")
        require(path.is_file(), (name,), "закрепленный файл отсутствует", "UNKNOWN")
        require(not path.is_symlink(), (name,), "вместо файла передана ссылка")
        raw = path.read_bytes()
        verify(raw, expected, (name,), name)
        return raw

    def module(self, name, *dependencies):
        expected = self.read(name)
        for dependency in dependencies:
            self.read(dependency)
        module = import_module(".".join(Path(name).with_suffix("").parts))
        require(Path(module.__file__).resolve().read_bytes() == expected, (name,), "загружена другая версия")
        return module

    @cached_property
    def r31(self):
        module = self.module(f"{R31_SOL}/sources.py", f"{R31_SOL}/manifest.json")
        verify(self.read(f"{R31_SOL}/manifest.json"), module.MANIFEST_SHA, (R31_SOL,), "описи Sol 1 R31")
        return module.Inputs(self.root)

    @cached_property
    def own(self):
        return self.module(f"{R31_SOL}/own.py", f"{R31_SOL}/sources.py", f"{R31_SOL}/arithmetic.py")

    @cached_property
    def schedule(self):
        slots = self.r31.r29.rows(self.read(f"{HQ}/r29/inputs/slots.csv"))
        by_slot = {row["slot"]: row for row in slots}
        require(len(slots) == len(by_slot) == 72, ("schedule",), "неполное или повторное расписание")
        return by_slot
