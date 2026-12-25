"""Подготовить одну задачу OWN на 28.02.2020 без запуска поиска"""
import csv
from fractions import Fraction
import io
import json
from pathlib import Path
import struct
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r34.results.astra import pins
from research.hq_reviews.r34.results.astra.pins import HQ, INPUTS, check, digest, read, rows

for module in ("contract.py", "coordinator.py"):
    read(pins.ROOT, HQ / "r29/results/astra" / module)
from research.hq_reviews.r29.results.astra import coordinator
from research.hq_reviews.r29.results.astra.contract import Calendar, unique

SIGNAL = "2020-02-28"
MODES = ("separate", "once")
CASES = [m+"/"+c for m in MODES for c in ("exact", "binary64")]
FILES = {"holdings.csv", "marks.csv", "state.csv", "forecast.json"}
encode = coordinator.intake.encode


def _reference(root, slot):
    check(type(slot) is dict and slot.get("model") in ("H", "B", "M") and slot.get("signal") == SIGNAL
          and slot.get("path") == "nominal" and slot.get("slot") in ("7", "8", "9"), "slot outside R34")
    ref = unique(rows(root, INPUTS / "next.csv"), slot["model"], SIGNAL)
    check(slot["slot"] == ref["slot"] and slot["previous_slot"] == ref["previous"]
          and ref["binding"] == "PASS" and ref["searches"] == "0"
          and slot["authorization"] == ref["authorization"] == "NOT_GRANTED", "slot or authorization")
    forecast = Calendar(root).check(slot)
    check(forecast["forecast_sha256"] == ref["forecast_sha256"], "forecast control")
    return ref, forecast


def _inventory(root, bound, ref):
    model = ref["model"]
    check(type(bound) is coordinator.adapter.PinnedPacket and type(bound.packet) is coordinator.intake.Packet,
          "PinnedPacket required")
    packet = bound.packet
    check((packet.model, packet.signal) == (model, SIGNAL), "foreign book or signal")
    check(bound.inventory is not None and bound.inventory_sha256 is not None, "missing external inventory", "UNKNOWN")
    check(type(bound.inventory) is bytes and type(bound.inventory_sha256) is str
          and digest(bound.inventory) == bound.inventory_sha256 == ref["inventory_sha256"]
          and bound.inventory == read(root, INPUTS / f"{model}.inventory.json"), "external inventory SHA-256")
    raw = read(root, INPUTS / f"{model}.account.json")
    check(digest(raw) == ref["account_sha256"] and json.loads(raw)["sha256"] == ref["snapshot_sha256"]
          and digest(read(root, INPUTS / f"{model}.queue.json")) == ref["queue_sha256"], "opening pins")
    check(type(packet.lock) is bytes and digest(packet.lock) == ref["packet_lock_sha256"], "packet lock SHA-256")
    return json.loads(packet.lock), json.loads(bound.inventory)["hashes"]


def _files(root, packet, hashes, lock, ref):
    files = packet.files
    check(type(files) is dict and not files.keys()-FILES, "unexpected file or evidence")
    check(FILES == files.keys(), "missing input file", "UNKNOWN")
    check(hashes.keys() == FILES and hashes == lock["hashes"]
          and hashes["forecast.json"] == ref["forecast_sha256"], "file inventory")
    for name in sorted(FILES):
        check(type(files[name]) is bytes and digest(files[name]) == hashes[name], name+" SHA-256")
    records = coordinator.kelly.records
    state, = records(files["state.csv"])
    check(state["nav_usd"] == ref["nav_usd"], "NAV differs from closing account")
    held = records(files["holdings.csv"])
    marks = records(files["marks.csv"])
    order = [r["security_id"] for r in held]
    active = [r["security_id"] for r in marks if r["active"] == "1"]
    check(active == lock["ids"] == json.loads(files["forecast.json"])["ids"]
          and order == [r["security_id"] for r in marks] and order[:len(active)] == active
          and len(set(order)) == len(order), "security order")
    exits = [(r["security_id"], int(r["held_shares"]), Fraction(r["mark_usd"])) for r in held[len(active):]]
    control = [(r["security_id"], int(r["shares"]), Fraction(r["mark_usd"]))
               for r in rows(root, INPUTS / "exits.csv") if (r["model"],r["signal"]) == (ref["model"], SIGNAL)]
    check(sorted(exits) == sorted(control) and all(q > 0 for _,q,_ in exits), "outside holdings")
    return dict(positions=len(order), held=sum(int(r["held_shares"]) > 0 for r in held),
                exits=len(exits), active=len(active), nav_usd=state["nav_usd"], settled_usd=state["settled_usd"],
                holdings_order_sha256=digest(encode(order)))


def _matrices(packet, lock, forecast):
    ids = lock["ids"]
    check(len(ids) == int(forecast["active"]) == 16 and digest(encode(ids)) == forecast["order_sha256"]
          and forecast["scenarios"] == "60" and forecast["weight"] == "1/60", "R26 forecast dimensions or order")
    check(type(packet.matrices) is dict and not packet.matrices.keys()-set(MODES), "extra matrix")
    check(packet.matrices.keys() == set(MODES), "missing matrix", "UNKNOWN")
    for mode in MODES:
        raw = packet.matrices[mode]
        expected = lock["matrices"][mode]
        check(type(raw) is bytes and digest(raw) == expected["file_sha256"], mode+" matrix file SHA-256")
        header, *values = csv.reader(io.StringIO(raw.decode()), strict=True)
        check(header == ids and len(values) == 60 and all(len(r) == 16 for r in values), mode+" matrix order")
        packed = struct.pack("<960d", *(float(x) for r in values for x in r))
        check(digest(packed) == expected["matrix_sha256"] == forecast[mode+"_sha256"], mode+" binary64 matrix")


def _description(root, folder, job, lock):
    files = {}
    for path in sorted(folder.rglob("*")):
        check(not path.is_symlink(), "workspace symlink")
        if path.is_file():
            files[path.relative_to(folder).as_posix()] = digest(path.read_bytes())
    for name, pin in job["hashes"].items():
        check(files.pop("input/"+name, None) == pin, "staged "+name)
    env = job["environment"]
    check(env["runtime"] == json.loads(read(root, HQ / "r25/environment.json"))
          and env["threads"] == dict.fromkeys(coordinator.THREADS, "1"), "R25 environment")
    if job["model"] == "M":
        spec = json.loads(read(root, HQ / "r27/results/sol_1/manifest.json"))
        groups = spec["groups"]
        copies = {x:x for x in (*groups["markowitz_check"], *groups["markowitz_future_search"],
                                str(HQ / "r26/results/astra/consumer.py"))}
        copies["worker.py"] = str(HQ / "r27/results/sol_1/worker.py")
        generated = ["seal.json"]
        seal = json.loads((folder / "seal.json").read_bytes())
        check(seal["packet"] == lock and seal["search"] is True, "Markowitz seal")
        cmd = ["python3.13", "-I", "-B", "worker.py", "search", files["seal.json"]]
        runtime = spec["future_search_environment"]
        python, packages = runtime["python"], runtime["dependencies"]
        check(packages == [name+"=="+env["runtime"][name] for name in ("numpy", "scipy")]
              and python == "CPython "+env["runtime"]["python"], "Markowitz runtime")
    else:
        copies = {"code/"+name:str(HQ / "r22/results/astra" / name)
                  for name in ("run.py", "search.py", "scenarios.py", "proof.py")}
        copies["code/r22_common.py"] = str(HQ / "r22/results/astra/common.py")
        copies["code/boundary.py"] = str(HQ / "r27/results/astra/boundary.py")
        generated = ["code/common.py", "code/inputs.json"]
        cmd = list(coordinator.kelly.legacy.COMMAND)
        python, packages = "CPython 3.13", []
    check(files.keys() == set(copies) | set(generated), "staged code coverage")
    for name, origin in copies.items():
        check(files[name] == pins.SPEC["sha256"][origin], "staged code "+name)
    check(job["command"] == cmd, "command differs from pinned adapter")
    return dict(command=cmd, files_sha256=files, source_paths=copies, generated=generated,
                manifest_sha256=pins.PIN, input_sha256=job["hashes"], packet_lock_sha256=job["packet_lock_sha256"],
                environment_sha256=digest(read(root, HQ / "r25/environment.json")),
                python=python, dependencies=packages, environment=env, runtime_status="UNKNOWN",
                authorization="NOT_GRANTED", executed=False)


def stage(root, slot, bound, work):
    """Вернуть переносимую квитанцию. При STOP или UNKNOWN каталог задачи не публикуется"""
    receipt = dict(status="STOP", step="SLOT", reason="", mode="OWN", authorization="NOT_GRANTED",
                   searches=0, issued=False, submission="STOP", proof_status="UNKNOWN")
    try:
        root, work = Path(root).resolve(), Path(work).absolute()
        ref, forecast = _reference(root, slot)
        receipt.update({k:slot[k] for k in ("slot", "path", "model", "signal", "previous_slot", "method")})
        receipt["step"] = "WORK"
        check(not work.exists() and not work.is_symlink(), "new work directory required")
        receipt["step"] = "INVENTORY"
        lock, hashes = _inventory(root, bound, ref)
        receipt["step"] = "FILES"
        sizes = _files(root, bound.packet, hashes, lock, ref)
        receipt["step"] = "MATRICES"
        _matrices(bound.packet, lock, forecast)
        receipt["step"] = "PREPARE"
        work.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work.parent) as tmp:
            folder = Path(tmp)/"job"
            job = coordinator.prepare(root, slot, bound, folder, mode="OWN")
            receipt["step"] = "RECEIPT"
            matrices = {mode:forecast[mode+"_sha256"] for mode in MODES}
            expected = {k:slot[k] for k in ("slot", "path", "model", "signal")}
            expected.update(mode="OWN", authorization="NOT_GRANTED", searches=0, hashes=hashes,
                            packet_lock_sha256=ref["packet_lock_sha256"], positions=sizes["positions"],
                            matrices=matrices, cwd=str(folder))
            for name in ("ledger_sha256", "bound_sha256", "inventory_sha256"):
                expected[name] = ref["inventory_sha256"]
            for name, value in expected.items():
                check(job[name] == value, "R29 receipt "+name)
            # У Марковица кортеж, у Келли список. Порядок четырех пар обязателен
            check(list(job["cases"]) == CASES, "R29 case order")
            receipt["step"] = "COMMAND"
            description = _description(root, folder, job, lock)
            receipt["step"] = "PUBLISH"
            check(not work.exists() and not work.is_symlink(), "work directory appeared")
            folder.rename(work)
        receipt.update(status="PASS", step="PREPARED", **sizes, scenarios=60, weight=forecast["weight"],
                       order_sha256=forecast["order_sha256"], hashes=hashes, matrices=matrices,
                       matrix_files={m:lock["matrices"][m]["file_sha256"] for m in MODES}, cases=list(job["cases"]),
                       description=description, command_sha256=digest(encode(description)),
                       account_sha256=ref["account_sha256"], snapshot_sha256=ref["snapshot_sha256"],
                       queue_sha256=ref["queue_sha256"], forecast_sha256=ref["forecast_sha256"],
                       **{k:job[k] for k in ("ledger_sha256", "bound_sha256", "inventory_sha256", "packet_lock_sha256")})
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, ArithmeticError, csv.Error) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else getattr(exc, "reason", str(exc))
        receipt.update(status=getattr(exc, "status", "UNKNOWN" if isinstance(exc, FileNotFoundError) else "STOP"),
                       reason=str(reason).replace(str(root), "ROOT").replace(str(work), "WORK"))
    return receipt
