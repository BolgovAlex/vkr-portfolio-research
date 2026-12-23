"""Доверенные входы и последовательность вызовов R29"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
HQ = Path("research/hq_reviews")
R25, R26, R27, R28, R29 = (HQ / f"r{n}" for n in range(25, 30))
ROLE = R29 / "results/astra"
ARCHIVE = R25 / "pilot/nominal"
MANIFEST = "cbc511472f1adac5350875f63c0a0f6b85794bcb23e6dfb7febe6d503f3918fd"
METHOD = {"H": "history", "B": "boosted_market", "M": "history"}
PATHS = ("nominal", "zero")
ERRORS = (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, ArithmeticError, csv.Error)


class Refusal(ValueError):
    def __init__(self, key, reason, status="STOP"):
        self.key, self.reason, self.status = key, reason, status
        super().__init__(f"{status} {key} {reason}")


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise Refusal(key, reason, status)


def digest(data):
    return sha256(data).hexdigest()


def read(root, rel):
    path = Path(root) / rel
    require(not path.is_symlink(), str(rel), "symlink")
    require(path.is_file(), str(rel), "missing file", "UNKNOWN")
    data = path.read_bytes()
    expected = MANIFEST if str(rel) == str(ROLE / "inputs.json") else SPEC["sha256"].get(str(rel))
    require(digest(data) == expected, str(rel), "SHA-256")
    return data


SPEC = json.loads(read(ROOT, ROLE / "inputs.json"))


def rows(root, rel):
    return list(csv.DictReader(io.StringIO(read(root, rel).decode("utf-8")), strict=True))


def audit(root):
    read(root, ROLE / "inputs.json")
    roles = json.loads(read(root, R29 / "inputs.json"))["roles"]
    for name, role in SPEC["roles"].items():
        require(role == roles[name], name, "R28 version")
    handoff = read(root, R29 / "inputs/handoff.sha256").decode().splitlines()
    declared = {name: sha for sha, name in (line.split() for line in handoff)}
    for folder in (R29, R28):
        for row in rows(root, folder / "inputs/kit.csv"):
            name, sha = row["path"], row["sha256"]
            if name in SPEC["sha256"]:
                require(declared.setdefault(name, sha) == sha, name, "conflicting kits")
    for name, pin in SPEC["sha256"].items():
        require(declared.get(name, pin) == pin, name, "handoff mismatch")
        read(root, name)


def unique(items, model, signal):
    found = [r for r in items if (r["model"], r["signal"]) == (model, signal)]
    require(len(found) == 1, (model, signal), "expected single row", "STOP" if found else "UNKNOWN")
    return found[0]


def identity(slot):
    return tuple(slot[k] for k in ("path", "model", "signal", "slot"))


class Calendar:
    """Сверка каждой строки с расписанием, окном и датированным прогнозом"""
    def __init__(self, root):
        self.slots = rows(root, R29 / "inputs/slots.csv")
        self.windows = rows(root, R25 / "inputs/windows.csv")
        self.forecasts = rows(root, R26 / "results/astra/output/intake.csv")
        require(len(self.slots) == 72 and len(self.windows) == 12 and len(self.forecasts) == 36,
                "calendar", "coverage")

    def check(self, slot):
        require(isinstance(slot, dict) and all(type(v) is str for v in slot.values()), "slot", "CSV strings")
        number = slot.get("slot", "")
        require(number in {str(n) for n in range(1, 73)}, number, "slot number")
        i = int(number) - 1
        require(slot == self.slots[i], number, "slot differs from HQ")
        path, model, signal, _ = key = identity(slot)
        window = self.windows[(i % 36)//3]
        require(path == PATHS[i//36] and model == tuple(METHOD)[i % 3]
                and slot["previous_slot"] == ("" if i % 36 < 3 else str(i-2))
                and all(slot[k] == window[k] for k in ("signal", "execution", "end", "sessions"))
                and "2019-12-31" <= signal < slot["execution"] <= slot["end"] <= "2020-12-30",
                key, "sequence or window")
        forecast = unique(self.forecasts, model, signal)
        require(slot["method"] == forecast["method"] == METHOD[model]
                and slot["execution"] == forecast["execution"] and forecast["forecast_status"] == "PASS"
                and slot["forecast_sha256"] == forecast["forecast_sha256"]
                and slot["representations"] == "4" and slot["authorization"] == "NOT_GRANTED",
                key, "forecast or authorization")
        return forecast


class Schedule:
    """Один проход по программе из двух независимых частей с остановкой при отказе"""
    def __init__(self, root):
        self.root, self.calendar = Path(root), Calendar(root)
        self.count, self.last, self.failure = 0, {}, None

    def _open(self):
        if self.failure is not None:
            raise self.failure

    def step(self, slot, previous, *, packet=None, work=None, mode=None):
        self._open()
        try:
            self.calendar.check(slot)
            path, model, signal, number = key = identity(slot)
            require(number == str(self.count+1), key, "out of order or repeated slot")
            prior = self.last.get((path, model))
            require(previous == prior and slot["previous_slot"] == (prior[3] if prior else ""),
                    key, "previous path, book or slot")
            if packet is None and work is None and mode is None:
                result = key
            else:
                from research.hq_reviews.r29.results.astra.coordinator import prepare
                result = prepare(self.root, slot, packet, work, mode=mode)
            self.last[path, model] = key
            self.count += 1
            return result
        except Refusal as exc:
            self.failure = exc
            raise

    def finish(self):
        self._open()
        if self.count != 72:
            self.failure = Refusal(self.count+1, "truncated schedule")
            raise self.failure
        return self.count
