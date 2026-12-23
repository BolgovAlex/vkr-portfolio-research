"""Одна строка программы, один проверенный счет, без разрешения поиска"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r29.results.astra.contract import (
    ARCHIVE, Calendar, ERRORS, ROOT, R25, R26, R27, R28, R29, Refusal, Schedule,
    digest, identity, read, require, rows, unique,
)

for module in (R28 / "results/astra/kelly.py", R27 / "results/sol_1/adapter.py",
               R27 / "results/sol_1/worker.py", R26 / "results/astra/intake.py"):
    read(ROOT, module)

from research.hq_reviews.r26.results.astra import intake
from research.hq_reviews.r27.results.sol_1 import adapter
from research.hq_reviews.r28.results.astra import kelly

THREADS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
           "BLIS_NUM_THREADS")


def launch(*args, **kwargs):
    """Фиксированный бюджет R29 равен нулю даже при подмене флага в команде"""
    raise Refusal("R29", "NOT_GRANTED")


def environment(root):
    return dict(runtime=json.loads(read(root, R25 / "environment.json")), threads=dict.fromkeys(THREADS, "1"))


def _inventory(pin, key):
    require(isinstance(pin, adapter.PinnedPacket), key, "PinnedPacket required")
    require(pin.inventory is not None and pin.inventory_sha256, key, "no external inventory", "UNKNOWN")
    require(type(pin.inventory) is bytes and type(pin.inventory_sha256) is str
            and digest(pin.inventory) == pin.inventory_sha256, key, "external inventory SHA-256")
    inv = json.loads(pin.inventory)
    require(type(inv) is dict and set(inv) == {"model", "signal", "hashes", "complete"}
            and intake.encode(inv) == pin.inventory, key, "inventory format")
    require((inv["model"], inv["signal"]) == key, key, "inventory book or date")
    require(inv["complete"] is True, key, "incomplete inventory", "UNKNOWN")
    require(type(inv["hashes"]) is dict and set(inv["hashes"]) == adapter.FILES, key, "inventory files")
    return inv


def _accept(root, slot, pin, mode):
    prior = Calendar(root).check(slot)
    path, m, t, _ = identity(slot)
    key = m, t
    require(mode in ("REPLAY", "OWN"), key, "mode required")
    if mode == "REPLAY":
        require(path == "nominal" and t in intake.SHORT, key, "archive scope")
    inv = _inventory(pin, key)
    packet = pin.packet
    require((packet.model, packet.signal) == key and set(packet.files) == adapter.FILES,
            key, "packet key or files")
    files = dict(packet.files)
    for name in sorted(files):
        require(type(files[name]) is bytes and digest(files[name]) == inv["hashes"][name],
                key, name+" inventory mismatch")
    source = kelly.Sources(root)
    forecast = source.catalog.forecast(m, t)
    lock = json.loads(forecast.lock)
    require(inv["hashes"]["forecast.json"] == prior["forecast_sha256"]
            and files["forecast.json"] == forecast.files["forecast.json"]
            and lock["execution"] == slot["execution"] and digest(intake.encode(lock["ids"])) == prior["order_sha256"]
            and packet.matrices == forecast.matrices
            and all(lock["matrices"][i]["matrix_sha256"] == prior[i+"_sha256"] for i in intake.MODES),
            key, "forecast or matrices")
    lock["hashes"] = inv["hashes"]
    require(type(packet.lock) is bytes and packet.lock == intake.encode(lock), key, "packet lock")
    ledger = pin.inventory_sha256
    if mode == "REPLAY":
        control = unique(rows(root, R29 / "inputs/transfers.csv"), m, t)
        require(control["scope"] == "NOMINAL" and control["bound_sha256"] == pin.inventory_sha256
                and control["packet_lock_sha256"] == digest(packet.lock), key, "archive binding")
        ledger = control["ledger_sha256"]
        trusted = source.catalog.nominal(forecast)
        require(trusted.files == files and trusted.lock == packet.lock, key, "nominal mismatch")
    else:
        # Полная проверка Sol 1 и отметок R25 на всех датах, в том числе для M
        kelly._account(source, key, files)
        for name, fields in zip(adapter.STATE_FILES, (intake.STATE, intake.HELD, intake.MARKS), strict=True):
            require(intake.table(kelly.records(files[name]), fields) == files[name], key, "noncanonical "+name)
        if t == intake.SHORT[0]:
            state, = kelly.records(files["state.csv"])
            amounts = [kelly.decision.exact(state[k], key, k) for k in intake.STATE[2:]]
            require(amounts == [100000, 100000, 0, 0], key, "initial account")
        # Catalog.bind на коротком отрезке требует архивную опись, даже если учет изменился
        if t in intake.SHORT:
            trusted = intake.Packet(m, t, intake.encode(lock), files, forecast.matrices)
        else:
            trusted = source.catalog.bind(forecast, {n: files[n] for n in adapter.STATE_FILES}, inv)
        require(trusted.lock == packet.lock and trusted.files == files, key, "OWN binding")
    receipt = dict(slot=slot["slot"], path=path, model=m, signal=t, mode=mode, ledger_sha256=ledger,
                   bound_sha256=pin.inventory_sha256, inventory_sha256=pin.inventory_sha256,
                   packet_lock_sha256=digest(trusted.lock))
    return source, adapter.PinnedPacket(trusted, pin.inventory, pin.inventory_sha256), receipt


def _own_early(root, source, packet, work):
    """Заменяется только привязка к nominal, используются прежние проверки задачи R22"""
    key = packet.model, packet.signal
    if packet.model == "M":
        sources = adapter.Sources(root)
        workspace, seal = adapter.stage(sources, packet, work, for_search=True)
        result = adapter.invoke(workspace, seal, "check", key)
        env = sources.spec["future_search_environment"]
        return adapter.Launch((sys.executable, "-I", "-B", str(workspace / "worker.py"), "search", seal),
                              workspace, workspace / "result", env["python"], tuple(env["dependencies"]),
                              json.loads(packet.lock)["hashes"], result["positions"], tuple(result["cases"]),
                              result["matrices"], result["execution"])
    work.mkdir()
    kelly.legacy._stage(source, packet, work, False)
    result = kelly.legacy._check(work, key, "inspect")
    return dict(result, argv=list(kelly.legacy.COMMAND), searches=0)


def _plan(root, slot, packet, work, mode):
    source, pin, receipt = _accept(root, slot, packet, mode)
    value = pin.packet
    key = value.model, value.signal
    work = Path(work).absolute()
    require(not work.exists() and not work.is_symlink(), key, "new work directory required")
    with tempfile.TemporaryDirectory(dir=work.parent) as tmp:
        stage = Path(tmp) / "job"
        if mode == "OWN" and value.signal in intake.SHORT:
            job = _own_early(root, source, value, stage)
        elif value.model == "M":
            job = adapter.prepare(root, pin, stage)
        else:
            job = kelly.prepare(root, pin, stage)
        if value.model == "M":
            require(job.execution == slot["execution"] and Path(job.command[3]) == stage.resolve() / "worker.py",
                    key, "M workspace")
            argv = ["python3.13", *job.command[1:3], "worker.py", *job.command[4:]]
            hashes, matrices, count, cases = job.input_sha256, job.matrix_sha256, job.positions, job.cases
        else:
            require(job["key"] == list(key) and job["searches"] == 0, key, "Kelly workspace")
            argv, hashes, matrices = job["argv"], job["hashes"], job["matrices"]
            count, cases = job["positions"], ["/".join(pair) for pair in job["modes"]]
        lock = json.loads(value.lock)
        require(hashes == lock["hashes"] == {p.name: digest(p.read_bytes()) for p in (stage/"input").iterdir()}
                and matrices == {k: v["matrix_sha256"] for k, v in lock["matrices"].items()}
                and count == len(kelly.records(value.files["holdings.csv"]))
                and list(cases) == [m+"/"+c for m in intake.MODES for c in ("exact", "binary64")],
                key, "prepared input differs")
        result = dict(receipt, positions=count, cases=cases, hashes=hashes, matrices=matrices, command=argv,
                      cwd=str(work), environment=environment(root), authorization="NOT_GRANTED", searches=0)
        stage.rename(work)
    return result


def _verify(root, slot, packet, evidence, out, mode):
    _, pin, receipt = _accept(root, slot, packet, mode)
    m, t = key = pin.packet.model, pin.packet.signal
    require(evidence is not None and Path(evidence).exists(), key, "no evidence", "UNKNOWN")
    require(mode == "REPLAY", key, "no transfer of archived proof to OWN")
    proof = Path(evidence)
    require(not proof.is_symlink() and proof.is_dir(), key, "evidence directory")
    folder = ARCHIVE / "decisions" / f"{m}_{t}"
    names = ("certificates.json",) if m == "M" else kelly.legacy.EVIDENCE
    out = Path(out)
    require(not out.exists() and not out.is_symlink(), key, "new target directory required")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        verified, copies = Path(tmp) / "verified", Path(tmp) / "proof"
        copies.mkdir()
        for name in names:
            f = proof / name
            require(f.is_file(), key, "missing "+name, "UNKNOWN")
            require(not f.is_symlink(), key, "symlink")
            raw = f.read_bytes()
            require(raw == read(root, folder / name), key, "archived evidence "+name)
            (copies / name).write_bytes(raw)
        engine = adapter if m == "M" else kelly
        checked = engine.verify(root, pin, copies, verified)
        raw = (verified / "targets.csv").read_bytes()
        role = "sol_1" if m == "M" else "astra"
        reference = rows(root, R27 / "results" / role / "output/targets.csv")
        targets = [r for r in reference if (r["model"], r["signal"]) == key]
        require(checked["certificates"] == 4 and len(targets) == checked["positions"]
                and len({r["security_id"] for r in targets}) == len(targets)
                and raw == read(root, folder / "targets.csv") == intake.table(targets, adapter.TARGET_FIELDS),
                key, "target verification")
        verified.rename(out)
    return dict(receipt, certificates=4, targets=len(targets), targets_sha256=digest(raw), searches=0)


def _call(fn, root, slot, *args):
    try:
        return fn(root, slot, *args)
    except Refusal:
        raise
    except ERRORS as exc:
        details = exc.strerror if isinstance(exc, OSError) else getattr(exc, "reason", str(exc))
        raise Refusal(getattr(exc, "key", slot.get("slot", "") if isinstance(slot, dict) else ""),
                      details, getattr(exc, "status", "STOP")) from exc


def prepare(root, slot, packet, work, *, mode):
    return _call(_plan, root, slot, packet, work, mode)


def verify(root, slot, packet, evidence, out, *, mode):
    return _call(_verify, root, slot, packet, evidence, out, mode)
