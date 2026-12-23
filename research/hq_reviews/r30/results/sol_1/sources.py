"""Закрепленные источники Sol 1 и канонический документ R30"""

from functools import cached_property
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import re


HQ = "research/hq_reviews"
R29 = f"{HQ}/r29"
R30 = f"{HQ}/r30"
SOL1 = f"{R29}/results/sol_1"
TERRA = f"{R29}/results/terra_a"
PILOT = f"{HQ}/r25/pilot/nominal"
SLOTS = f"{R29}/inputs/slots.csv"
SLOT_KEY = ("path", "model", "signal", "slot")
MANIFEST_PATH = Path(__file__).with_name("manifest.json")
MANIFEST_SHA = "bf1e9392ed19bb7439e4aa3d4c646bfa3c0d7cc8a593c0b4101ed95e94ddf903"
HEX256 = re.compile("[0-9a-f]{64}")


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


def encode(document):
    return json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def hash_field(value, key, label):
    require(value is not None and value != "", key, f"отсутствует {label}", "UNKNOWN")
    require(type(value) is str and HEX256.fullmatch(value), key, f"неверная запись SHA-256 {label}")


def verify(raw, expected, key, label):
    hash_field(expected, key, label)
    require(raw is not None, key, f"отсутствуют байты {label}", "UNKNOWN")
    require(type(raw) is bytes and digest(raw) == expected, key, f"SHA-256 отличается для {label}")


class Inputs:
    def __init__(self, root):
        self.root = Path(root).resolve()
        raw = MANIFEST_PATH.read_bytes()
        verify(raw, MANIFEST_SHA, ("manifest.json",), "манифест Sol 1")
        self.notes = json.loads(raw)

    def read(self, name):
        path = self.root / name
        expected = self.notes["sha256"].get(name)
        require(expected, (name,), "файл вне описи Sol 1")
        require(path.is_file(), (name,), "закрепленный файл отсутствует", "UNKNOWN")
        require(not path.is_symlink(), (name,), "вместо закрепленного файла передана ссылка")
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
        module = self.module(f"{SOL1}/sources.py")
        verify(self.read(f"{SOL1}/manifest.json"), module.MANIFEST_SHA, (SOL1,), "опись Sol 1 R29")
        return module

    @cached_property
    def schedule(self):
        slots = self.r29.rows(self.read(SLOTS))
        by_slot = {row["slot"]: row for row in slots}
        require(len(slots) == len(by_slot) == 72, ("slots",), "неполное или повторное расписание")
        return by_slot

    def terra_access(self):
        return self.module(f"{TERRA}/access.py", f"{TERRA}/prices.py")
