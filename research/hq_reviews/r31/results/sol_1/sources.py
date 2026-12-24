"""Опись входов R31 Sol 1"""

from functools import cached_property
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import re


HQ = "research/hq_reviews"
R31 = f"{HQ}/r31"
R30_SOL = f"{HQ}/r30/results/sol_1"
R30_ASTRA = f"{HQ}/r30/results/astra"
R29_SOL = f"{HQ}/r29/results/sol_1"
R20 = f"{HQ}/r20/results/sol_1/run.py"
PILOT = f"{HQ}/r25/pilot/nominal"
SLOT_KEY = ("path", "model", "signal", "slot")
ISSUE = ("model", "signal", "security_id")
SEMANTIC_CASES = [f"{interp}/{kind}" for interp in ("separate", "once") for kind in ("exact", "binary64")]
MANIFEST = Path(__file__).with_name("manifest.json")
MANIFEST_SHA = "eff47a8626e5a14b2bd0e236b7ad334ec68802c72db7ec7968b864064150031b"
SHA = re.compile("[0-9a-f]{64}")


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


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def hash_field(value, key, label):
    require(value is not None and value != "", key, f"нет SHA-256 {label}", "UNKNOWN")
    require(type(value) is str and SHA.fullmatch(value), key, f"неверная запись SHA-256 {label}")


def verify(raw, expected, key, label):
    hash_field(expected, key, label)
    require(raw is not None, key, f"нет байтов {label}", "UNKNOWN")
    require(type(raw) is bytes and digest(raw) == expected, key, f"SHA-256 отличается для {label}")


class Inputs:
    def __init__(self, root):
        self.root = Path(root).resolve()
        raw = MANIFEST.read_bytes()
        verify(raw, MANIFEST_SHA, ("manifest.json",), "описи R31 Sol 1")
        self.notes = json.loads(raw)

    def read(self, name):
        path = self.root / name
        expected = self.notes["sha256"].get(name)
        require(expected, (name,), "файл вне описи R31")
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
    def r29(self):
        module = self.module(f"{R29_SOL}/sources.py")
        verify(self.read(f"{R29_SOL}/manifest.json"), module.MANIFEST_SHA, (R29_SOL,), "описи Sol 1 R29")
        return module

    @cached_property
    def schedule(self):
        records = self.r29.rows(self.read(f"{HQ}/r29/inputs/slots.csv"))
        by_slot = {row["slot"]: row for row in records}
        require(len(records) == len(by_slot) == 72, ("schedule",), "неполное или повторное расписание")
        return by_slot

    @cached_property
    def r30(self):
        return self.module(f"{R30_SOL}/packet.py", f"{R30_SOL}/sources.py", f"{R30_SOL}/manifest.json")

    @cached_property
    def r20(self):
        return self.module(R20)

    def bind_own(self, account, inventory, inventory_sha256):
        binder = self.module(f"{R29_SOL}/binding.py", f"{R29_SOL}/sources.py", f"{R29_SOL}/manifest.json")
        return binder.bind_decision(self.root, account, inventory, inventory_sha256, mode="OWN")
