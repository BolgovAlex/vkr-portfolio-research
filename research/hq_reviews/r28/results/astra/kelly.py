"""Прием одной задачи H или B и отдельная проверка уже полученного доказательства"""
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[5]
R28 = Path("research/hq_reviews/r28")
ROLE = R28 / "results/astra"
PIN = "c7b5914f6b70cf1c439816b4bd5c1add50ce00cd281145a308f1790156d963f6"


def pinned(root, path):
    raw = (root / ROLE / "inputs.json").read_bytes()
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("R28 inputs.json SHA-256")
    file = root / path
    data = file.read_bytes()
    if file.is_symlink() or sha256(data).hexdigest() != json.loads(raw)["sha256"][str(path)]:
        raise ValueError(f"{path} SHA-256")
    return data


sys.path.insert(0, str(ROOT))
for module in ("r27/results/astra/sources.py", "r27/results/astra/kelly.py",
               "r27/results/astra/boundary.py", "r27/results/sol_1/adapter.py",
               "r26/results/sol_1/decision.py", "r26/results/astra/intake.py"):
    pinned(ROOT, R28.parent / module)

from research.hq_reviews.r26.results.astra import intake
from research.hq_reviews.r26.results.sol_1 import decision
from research.hq_reviews.r27.results.astra import kelly as legacy
from research.hq_reviews.r27.results.astra.sources import (
    A26, METHOD, MODES, R25, Refusal, Sources, digest, records, require, select,
)
from research.hq_reviews.r27.results.sol_1.adapter import PinnedPacket, STATE_FILES, FILES


def account(source, state, positions, complete):
    """Сверка с исходной сеткой и допуском отметок на одном сигнале"""
    signal = state["signal"]

    def dated(path):
        return [r for r in source.csv(R25 / path) if r["signal"] == signal]

    window, = dated("inputs/windows.csv")
    return decision.prepare(
        state, positions, inventory_complete=complete, inventory_as_of_utc=signal+"T23:00:00+00:00",
        window=window, universe=dated("inputs/universe.csv"), marks=dated("results/sol_1/output/marks.csv"),
    )


def _account(source, key, files):
    def rows(name, fields):
        data = records(files[name])
        require(data, key, "account", "missing rows "+name, "UNKNOWN")
        require(all(list(r) == fields and None not in r.values() for r in data),
                key, "account", "schema "+name)
        return data

    states = rows("state.csv", intake.STATE)
    require(len(states) == 1 and (states[0]["model"], states[0]["signal"]) == key,
            key, "account", "book or signal")
    held = rows("holdings.csv", intake.HELD)
    marks = rows("marks.csv", intake.MARKS)
    expected = account(source, states[0], held, True)
    # Полная опись нужна даже для нулевых остатков активных выпусков
    for name, actual, trusted in (("marks", marks, expected.marks), ("holdings", held, expected.holdings)):
        ids = [r["security_id"] for r in actual]
        require(len(ids) == len(set(ids)), key, "account", "duplicate "+name)
        for row in trusted:
            sid = row["security_id"]
            require(sid in ids, (*key, sid), "account", "missing "+name, "UNKNOWN")
        require(ids == [r["security_id"] for r in trusted], key, "account", "composition or order "+name)
        for row, reference in zip(actual, trusted, strict=True):
            issue = (*key, row["security_id"])
            require(row["mark_usd"] != "", issue, "account", "missing price", "UNKNOWN")
            require(row == reference, issue, "account", "mismatch "+name)


def _external(source, pin, key):
    packet, raw = pin.packet, pin.inventory
    require(type(raw) is bytes and type(pin.inventory_sha256) is str and digest(raw) == pin.inventory_sha256,
            key, "inventory", "external SHA-256")
    inv = json.loads(raw)
    require(type(inv) is dict and set(inv) == {"model", "signal", "hashes", "complete"}
            and intake.encode(inv) == raw, key, "inventory", "noncanonical inventory")
    require((inv["model"], inv["signal"]) == key, key, "inventory", "book or signal")
    require(inv["complete"] is True, key, "inventory", "incomplete inventory", "UNKNOWN")
    files = dict(packet.files)
    require(set(files) == FILES and type(inv["hashes"]) is dict and set(inv["hashes"]) == FILES,
            key, "inventory", "file set")
    for name, data in sorted(files.items()):
        require(type(data) is bytes and digest(data) == inv["hashes"][name], key, "inventory", name+" SHA-256")
    if key[1] in intake.SHORT:
        return source.authenticate(packet)

    forecast = source.catalog.forecast(*key)
    lock = json.loads(forecast.lock)
    prior = select(source.csv(A26 / "output/intake.csv"), *key)
    require(prior["forecast_status"] == "PASS" and prior["method"] == METHOD[key[0]]
            and prior["execution"] == lock["execution"] and prior["order_sha256"] == digest(intake.encode(lock["ids"]))
            and prior["forecast_sha256"] == inv["hashes"]["forecast.json"]
            and files["forecast.json"] == forecast.files["forecast.json"]
            and all(prior[m+"_sha256"] == lock["matrices"][m]["matrix_sha256"] for m in MODES),
            key, "forecast", "R26 forecast or order")
    require(packet.matrices == forecast.matrices, key, "forecast", "matrix mismatch")
    _account(source, key, files)
    bound = source.catalog.bind(forecast, {n: files[n] for n in STATE_FILES}, inv)
    require(packet.lock == bound.lock, key, "inventory", "packet manifest mismatch")
    return bound


def _accept(root, value):
    pin = isinstance(value, PinnedPacket)
    packet = value.packet if pin else value
    key = getattr(packet, "model", ""), getattr(packet, "signal", "")
    try:
        source = Sources(root)
        require(key[0] in METHOD and key[1] in source.catalog.calendar, key, "source", "book or signal")
        # Обычный Packet по-прежнему требует полного совпадения с эталоном R27
        return source, _external(source, value, key) if pin else source.authenticate(packet)
    except Refusal:
        raise
    except decision.Refusal as exc:
        raise Refusal(exc.key, "account", str(exc), exc.status) from exc
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError, ArithmeticError, csv.Error) as exc:
        status = getattr(exc, "status", "UNKNOWN" if isinstance(exc, FileNotFoundError) else "STOP")
        raise Refusal(key, "source", exc.strerror if isinstance(exc, OSError) else str(exc), status) from exc


def prepare(root, packet, work):
    """Сформировать вход и описание команды без запуска поиска"""
    source, bound = _accept(root, packet)
    key = bound.model, bound.signal
    work = Path(work).absolute()
    require(not work.exists() and not work.is_symlink(), key, "prepare", "new work directory required")
    with tempfile.TemporaryDirectory(dir=work.parent) as tmp:
        stage = Path(tmp) / "stage"
        stage.mkdir()
        legacy._stage(source, bound, stage, False)
        result = legacy._check(stage, key, "inspect")
        dependencies = {str(f.relative_to(stage)): digest(f.read_bytes()) for f in sorted(stage.glob("code/*"))}
        stage.rename(work)
    return dict(result, cwd=str(work), argv=list(legacy.COMMAND), python="CPython 3.13",
                packages=[], dependencies=dependencies, searches=0)


def verify(root, packet, evidence, out):
    """Снова проверить состояние, доказательство и количества до публикации"""
    source, bound = _accept(root, packet)
    key = bound.model, bound.signal
    require(evidence is not None and Path(evidence).is_dir(), key, "verify", "no evidence", "UNKNOWN")
    evidence, out = Path(evidence), Path(out)
    require(not evidence.is_symlink(), key, "verify", "symlink")
    require(not out.exists() and not out.is_symlink(), key, "verify", "new output directory required")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        legacy._stage(source, bound, work, True)
        (work / "evidence").mkdir()
        for name in legacy.EVIDENCE:
            file = evidence / name
            require(file.is_file(), key, "verify", name+" missing", "UNKNOWN")
            require(not file.is_symlink(), key, "verify", name+" symlink")
            (work / "evidence" / name).write_bytes(file.read_bytes())
        result = legacy._check(work, key, "verify")
        raw = (work / "confirmed.csv").read_bytes()
        rows = records(raw)
        require(result["certificates"] == 4 and len(rows) == result["positions"]
                and len({r["security_id"] for r in rows}) == len(rows)
                and all(list(r) == legacy.TARGET and (r["model"], r["signal"]) == key for r in rows),
                key, "verify", "coverage")
        out.mkdir()
        (out / "targets.csv").write_bytes(raw)
        return dict(result, targets_sha256=digest(raw), searches=0)
