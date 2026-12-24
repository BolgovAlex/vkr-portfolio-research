"""Авторские проверки передачи и отказов, без потребителя Sol 1"""
from contextlib import contextmanager
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r32.results.astra import example, pins, producer
from research.hq_reviews.r31.results.astra import attempt, fixtures, state
from research.hq_reviews.r31.results.astra.contract import Calendar, digest, encode, identity, require


@contextmanager
def isolated():
    opened, popen = Path.open, subprocess.Popen
    forbidden = []

    def guard(path, *args, **kwargs):
        if "/pilot/nominal/" in str(path) or path.name in {
                "targets.csv", "test_only.json", "prefixes.csv", "handoffs.csv", "handoff.csv", "receipts.csv"}:
            forbidden.append(path.name)
            raise AssertionError("reference inside simulate")
        return opened(path, *args, **kwargs)

    def launch(cmd, *args, **kwargs):
        script = Path(cmd[4]).name
        allowed = (script in ("check_math.py", "derive.py", "emit.py") or
                   (script, cmd[5]) in (("boundary.py", "inspect"), ("worker.py", "check")))
        if tuple(cmd[1:4]) != ("-I", "-S", "-B") or not allowed:
            forbidden.append(script)
            raise AssertionError("unexpected process")
        return popen(cmd, *args, **kwargs)

    with patch.object(Path, "open", guard), patch("subprocess.Popen", launch):
        yield
    require(not forbidden, "isolation", "forbidden call")


def accepted(root, work):
    folder = work / "six"
    rows = []
    for number in range(1, 7):
        slot, packet, options = example.inputs(root, number)
        original = encode(options["previous"])
        calls = []

        def observed(request):
            current = json.loads((folder / "state.json").read_bytes())
            entry = current["journal"]["events"][-1]
            commitment = current["manifest"]["commitments"][-1]
            require(entry["event"] == "BEGIN" and entry == request["begin"] and entry["slot"] == slot
                    and commitment == {"begin_sha256": digest(encode(entry))}
                    and request["begin_sha256"] == commitment["begin_sha256"]
                    and request["scope"] == "TEST_ONLY" and request["authorization"] == "NOT_GRANTED"
                    and set(request) == {"scope", "authorization", "begin_sha256", "attempt_sha256", "begin"},
                    identity(slot), "durable BEGIN")
            calls.append(number)
            return options["runner"](request)

        with isolated():
            delivery = producer.simulate(root, slot, packet, folder, **dict(options, runner=observed))
        require(calls == [number] and encode(options["previous"]) == original, number, "callback or mutated snapshot")
        rows.append(example.compare(root, folder, slot, packet, options, delivery))
    require((folder / "state.json").read_bytes() == pins.read(root, pins.PRIOR / "output/test_only.json"),
            "six", "R31 journal differs")
    return rows


def refusals(root, work):
    first = example.inputs(root, 1)
    january = example.inputs(root, 4)
    slot, packet, options = january
    previous = options["previous"]
    zero = options["real_limit"]
    # Независимый начальный префикс января только для отрицательных тестов
    doc = json.loads(pins.read(root, pins.PRIOR / "output/test_only.json"))
    del doc["journal"]["events"][6:], doc["results"][3:], doc["manifest"]["commitments"][3:]
    prefix = encode(doc)
    require(digest(prefix) == options["prefix_sha256"], "fixture", "January prefix")
    rows = []

    def reject(name, reason, *, source=january, raw=prefix, status="STOP", expected_calls=0,
               directory=None, **changes):
        folder = directory or (work / name)
        if directory is None and raw is not None:
            folder.mkdir()
            (folder / "state.json").write_bytes(raw)
        current, account, params = source
        params = dict(params, **changes)
        calls = []

        def observed(request):
            calls.append(name)
            return params["runner"](request)

        with isolated():
            try:
                producer.simulate(root, current, account, folder, **dict(params, runner=observed))
            except attempt.Stopped as exc:
                report = exc.report
            else:
                raise AssertionError(name+" accepted")
            stop = (folder / "stop.json").read_bytes()
            require(stop == encode(report) and report["step_status"] == status and report["reason"] == reason
                    and report["submission"] == "STOP" and not report["decision_issued"]
                    and report["authorization"] == "NOT_GRANTED" and report["searches"] == 0,
                    name, (status, reason, report["step_status"], report["reason"]))
            path = folder / "state.json"
            before = path.read_bytes() if path.exists() else None
            try:
                producer.simulate(root, slot, packet, folder, **dict(options, runner=observed))
            except attempt.Stopped as exc:
                require(encode(exc.report) == stop, name, "lost refusal")
            else:
                raise AssertionError(name+" continued")
            require(len(calls) == expected_calls and (path.read_bytes() if path.exists() else None) == before,
                    name, "callback or write after refusal")
        rows.append(dict(case=name, slot=current["slot"], status=status, stage=report["stage"], reason=reason,
                         callbacks=len(calls), continuation="STOP", searches=report["searches"],
                         submission=report["submission"], authorization=report["authorization"]))

    for name, value in (("SIMULATED", state.remaining(3)), ("BOOL", dict(zero, decisions=False)),
                        ("FLOAT", dict(zero, kelly=0.0)), ("NEGATIVE", dict(zero, markowitz=-1)),
                        ("NONZERO", dict(zero, decisions=1)), ("EXTRA", dict(zero, extra=0)),
                        ("MISSING", {"decisions":0, "kelly":0}), ("NONE", None)):
        reject("LIMIT_"+name, "real limit", real_limit=value)
    reject("WRONG_ATTEMPT", "wrong attempt", attempt_sha256="f"*64)
    reject("PREFIX", "prefix SHA-256", prefix_sha256=None)
    reject("OTHER_BOOK_END", "previous book or path", previous_sha256=doc["results"][1]["end_sha256"])
    reject("NO_PREVIOUS_PIN", "previous document SHA-256", previous_document_sha256=None)
    reject("FIRST_PREVIOUS", "unexpected previous", source=first, raw=None, previous=previous)
    reject("FIRST_PIN", "unexpected previous", source=first, raw=None,
           previous_document_sha256=options["previous_document_sha256"])
    reject("SNAPSHOT_ONLY", "previous document SHA-256", previous=dict(previous, snapshot_sha256="a"*64))
    reject("EXTRA_END", "previous account or slot", previous=dict(previous, end_sha256=options["previous_sha256"]))
    reject("OTHER_BOOK_SLOT", "previous account or slot", previous=dict(previous, slot=Calendar(root).slots[1]))
    reject("INVENTORY", "external inventory SHA-256",
           source=(slot, replace(packet, inventory_sha256="b"*64), options))
    changed = fixtures.samples.packet(root, slot, "OWN", change="CASH")
    reject("CASH", "previous account or slot", source=(slot, changed, options))
    # При отдельной корректной привязке измененного счета старое доказательство также непригодно
    synthetic = dict(previous, inventory_sha256=changed.inventory_sha256)
    reject("CASH_REBOUND", "current weights or exit turnover differ", source=(slot, changed, options),
           previous=synthetic, previous_document_sha256=digest(encode(synthetic)), expected_calls=1)
    reject("REPEAT", "repeated or out-of-order key", source=first, prefix_sha256=digest(prefix))
    reject("BEYOND_SIX", "short example only", source=(Calendar(root).slots[6], packet, options))
    wrong = json.loads(prefix)
    # Перепривязать измененный BEGIN другой книги, чтобы дойти до проверки формулы
    begin, end = wrong["journal"]["events"][2:4]
    begin["remaining"] = wrong["results"][1]["remaining"] = zero
    end["begin_sha256"] = digest(encode(begin))
    pair = dict(begin_sha256=end["begin_sha256"], end_sha256=digest(encode(end)))
    wrong["manifest"]["commitments"][1] = pair
    wrong["results"][1].update(pair)
    raw = encode(wrong)
    reject("CHANGED_PREFIX", "prefix SHA-256", raw=raw)
    reject("PAST_BUDGET", "prefix budget", raw=raw, prefix_sha256=digest(raw))
    with patch.object(state, "remaining", return_value=dict(state.remaining(3), kelly=0)):
        reject("CURRENT_ZERO", "exhausted budget")
    with patch.object(state, "remaining", return_value=dict(state.remaining(3), decisions=68)):
        reject("CURRENT_OFF_BY_ONE", "current budget")
    reject("NO_ANSWER", "missing response", runner=lambda request: None, expected_calls=1, status="UNKNOWN")
    reject("SUPPLIED_TARGETS", "unexpected file or supplied targets", expected_calls=1,
           runner=lambda request: fixtures.reply(request, {"targets.csv":b""}))
    reject("FOREIGN_PROOF", "foreign response binding", expected_calls=1,
           runner=lambda request: dict(options["runner"](request), begin_sha256="f"*64))

    proof = "research/hq_reviews/r25/pilot/nominal/decisions/H_2020-01-31/proof.json"
    with patch.dict(pins.SPEC["sha256"], {proof: "c"*64}):
        reject("EVIDENCE_PIN", "recorded evidence SHA-256", expected_calls=1)

    class Interrupted(BaseException):
        pass

    def interrupt(request):
        raise Interrupted

    folder = work / "INTERRUPTION"
    folder.mkdir()
    (folder / "state.json").write_bytes(prefix)
    with isolated():
        try:
            producer.simulate(root, slot, packet, folder, **dict(options, runner=interrupt))
        except Interrupted:
            pass
        else:
            raise AssertionError("interruption expected")
    reject("INTERRUPTION", "unfinished BEGIN", directory=folder)
    return rows


if __name__ == "__main__":
    pins.audit(pins.ROOT)
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        if sys.argv[1:] != ["--refusals"]:
            print("PASS steps", len(accepted(pins.ROOT, work)))
        print("PASS refusals", len(refusals(pins.ROOT, work)))
