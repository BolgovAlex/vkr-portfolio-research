"""Закрепленные источники Sol 1 R33 и точные значения"""

from fractions import Fraction
from functools import cached_property
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import re


HQ = "research/hq_reviews"
R33 = f"{HQ}/r33"
R29_SOL = f"{HQ}/r29/results/sol_1"
R30_SOL2 = f"{HQ}/r30/results/sol_2"
LEDGER = f"{HQ}/r26/results/sol_2/month_ledger.py"
R32_SOL = f"{HQ}/r32/results/sol_1"
SLOT_KEY = ("path", "model", "signal", "slot")
MODE = "first_open_strictly_after"
FIRST, LAST = "2020-02-03", "2020-02-28"
MANIFEST = Path(__file__).with_name("manifest.json")
MANIFEST_SHA = "378d08ddb15bfbb3cfc83cad379f8e8213e978bf0b7c6173c66f7bbd3d07070a"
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


def exact(value, key, name):
    require(value is not None and value != "", key, f"неизвестно {name}", "UNKNOWN")
    require(type(value) in (str, int, Fraction), key, f"{name} требует точной записи")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError, OverflowError):
        raise Refusal("STOP", key, f"{name} требует конечного точного числа") from None


def document(raw, key, label) -> dict:
    item = json.loads(raw)
    if type(item) is not dict or encode(item) != raw:
        raise Refusal("STOP", key, f"неверная каноническая запись {label}")
    return item


class Inputs:
    def __init__(self, root):
        self.root = Path(root).resolve()
        raw = MANIFEST.read_bytes()
        verify(raw, MANIFEST_SHA, ("manifest",), "описи R33 Sol 1")
        self.notes = json.loads(raw)

    def read(self, name):
        path = self.root / name
        expected = self.notes["sha256"].get(name)
        require(expected is not None, (name,), "файл вне описи R33")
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
        slots = self.r29.rows(self.read(f"{HQ}/r29/inputs/slots.csv"))
        by_slot = {row["slot"]: row for row in slots}
        require(len(slots) == len(by_slot) == 72, ("schedule",), "неполное или повторное расписание")
        return by_slot

    @cached_property
    def ledger(self):
        return self.module(LEDGER)

    @cached_property
    def binder(self):
        return self.module(f"{R29_SOL}/binding.py", f"{R29_SOL}/sources.py", f"{R29_SOL}/manifest.json")

    @cached_property
    def february(self):
        # Подготовка штабных документов использует закрепленные прежние модули
        others = [name for name in self.notes["february_modules"] if name != f"{R33}/february.py"]
        module = self.module(f"{R33}/february.py", *others)
        require(module.ROOT == self.root, ("february",), "загружена подготовка другого рабочего дерева")
        return module
