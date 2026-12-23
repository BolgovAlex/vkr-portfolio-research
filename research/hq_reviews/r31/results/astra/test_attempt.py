"""Авторские проверки на фиксированных свидетельствах, без запусков оптимизатора"""
from contextlib import contextmanager
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r31.results.astra import attempt, fixtures
from research.hq_reviews.r31.results.astra.contract import (
    Calendar, PRIOR, R31, audit, coordinator, digest, encode, identity, journal, require, rows, unique,
)


@contextmanager
def isolated():
    # Запрещаем шагу обращаться к архиву и к готовым количествам
    opened, popen = Path.open, subprocess.Popen
    forbidden = []

    def guarded(path, *args, **kwargs):
        if "/pilot/nominal/" in str(path) or path.name == "targets.csv":
            forbidden.append(path.name)
            raise AssertionError("archived answer")
        return opened(path, *args, **kwargs)

    def check(cmd, *args, **kwargs):
        script = Path(cmd[4]).name
        allowed = (script in ("check_math.py", "derive.py") or
                   (script, cmd[5]) in (("boundary.py", "inspect"), ("worker.py", "check")))
        if tuple(cmd[1:4]) != ("-I", "-S", "-B"):
            allowed = False
        if not allowed:
            forbidden.append(script)
            raise AssertionError("unexpected process")
        return popen(cmd, *args, **kwargs)

    with patch.object(Path, "open", guarded), patch("subprocess.Popen", check):
        yield
    require(not forbidden, "isolation", "forbidden call")


class Example:
    def __init__(self, root, work, name):
        self.root, self.folder = root, work / name
        self.attempt_sha = digest(encode(["R31", "TEST_ONLY", name]))
        self.calls, self.prefix, self.last = 0, None, {}
        self.environment = coordinator.environment(root)
        self.replies = {}

    def call(self, slot, packet, files, change=None, **options):
        def recorded(request):
            self.calls += 1
            n = int(slot["slot"])
            current = json.loads((self.folder / "state.json").read_bytes())
            entry = current["journal"]["events"][-1]
            pin = current["manifest"]["commitments"][-1]
            require(len(current["journal"]["events"]) == 2*n-1
                    and entry == request["begin"] and entry["event"] == "BEGIN"
                    and pin == {"begin_sha256": digest(encode(entry))}
                    and pin["begin_sha256"] == request["begin_sha256"]
                    and not {"targets_sha256","evidence_sha256","end_sha256"}.intersection(entry)
                    and request["scope"] == "TEST_ONLY" and request["authorization"] == "NOT_GRANTED",
                    identity(slot), "BEGIN before callback")
            response = fixtures.reply(request, files)
            self.replies[slot["slot"]] = response
            return response if change is None else change(response)

        book = slot["path"], slot["model"]
        params = dict(attempt_sha256=self.attempt_sha, previous_sha256=self.last.get(book),
                      prefix_sha256=self.prefix, environment=self.environment, scope="TEST_ONLY", runner=recorded)
        with isolated():
            report = attempt.step(self.root, slot, packet, self.folder, **{**params, **options})
        self.prefix = report["prefix_sha256"]
        self.last[book] = report["end_sha256"]
        require(self.prefix == digest((self.folder / "state.json").read_bytes())
                and report["certificate_status"] == "PASS" and report["certificates"] == 4
                and report["provenance_status"] == "UNKNOWN" and report["step_status"] == "PASS"
                and report["authorization"] == "NOT_GRANTED" and report["submission"] == "STOP"
                and not report["decision_issued"] and not {"decision", "targets", "decision_sha256"}.intersection(report),
                identity(slot), "test boundaries")
        return report


def cases(root):
    return [(slot, fixtures.samples.packet(root, slot, "OWN"), fixtures.recorded(root, slot))
            for slot in Calendar(root).slots[:6]]


def accepted(root, work, inputs):
    series = Example(root, work, "recorded")
    reports = []
    for slot, packet, files in inputs:
        result = series.call(slot, packet, files)
        # Сравнение только после вычисления хеша и END
        reference = unique(rows(root, PRIOR / "output/receipts.csv"), slot["model"], slot["signal"])
        require(result["targets_sha256"] == reference["targets_sha256"]
                and result["size"] == int(reference["targets"]), identity(slot), "R30 target comparison")
        reports.append(result)
    raw = json.loads((series.folder / "state.json").read_bytes())
    for i, item in enumerate(reports):
        begin, end = raw["journal"]["events"][2*i:2*i+2]
        pin = raw["manifest"]["commitments"][i]
        journal._end(end, begin, identity(begin["slot"]))
        require(digest(encode(begin)) == pin["begin_sha256"] == item["begin_sha256"]
                and digest(encode(end)) == pin["end_sha256"] == item["end_sha256"]
                and begin["remaining"] == dict(decisions=72-i, kelly=192-4*(i-i//3), markowitz=96-4*(i//3))
                and begin["previous_sha256"] == (reports[i-3]["end_sha256"] if i >= 3 else None),
                item["slot"], "recorded prefix")
    return reports, raw, series.replies


def negatives(root, work, inputs, originals):
    results = []
    first, second, third, january = inputs[:4]

    def refuse(label, series, args, expected, message, calls=0, **options):
        before = series.calls
        try:
            series.call(*args, **options)
        except attempt.Stopped as exc:
            row = exc.report
            require(exc.status == expected and message in exc.reason and series.calls-before == calls
                    and not row["decision_issued"] and row["submission"] == "STOP",
                    label, str(exc))
            results.append((label, row, calls))
            return row
        raise AssertionError(label+" accepted")

    with patch("subprocess.Popen") as proc:
        for args in (first, second, third):
            slot, packet, _ = args
            try:
                attempt.step(root, slot, packet, work / "denied", runner=lambda _: None)
            except attempt.Stopped as exc:
                require(exc.reason == "NOT_GRANTED" and exc.report["stage"] == "GATE", identity(slot), "gate")
                results.append(("REAL_DENIED", exc.report, 0))
            else:
                raise AssertionError("launch accepted")
        proc.assert_not_called()

    series = Example(root, work, "duplicate")
    series.call(*first)
    stopped = refuse("REPEAT", series, first, "STOP", "repeated")
    require(refuse("AFTER_REPEAT", series, second, "STOP", "repeated") == stopped,
            "repeat", "first refusal was overwritten")

    class Crash(BaseException):
        pass

    def interrupt(_):
        raise Crash()

    series = Example(root, work, "interrupted")
    series.call(*first)
    try:
        series.call(*second, change=interrupt)
    except Crash:
        pending = json.loads((series.folder / "state.json").read_bytes())
        require(len(pending["journal"]["events"]) == 3 and
                set(pending["manifest"]["commitments"][-1]) == {"begin_sha256"}, "interrupt", "pending")
    else:
        raise AssertionError("crash swallowed")
    recovered = Example(root, work, "interrupted")
    recovered.prefix = series.prefix
    stop = refuse("INTERRUPTED", recovered, second, "STOP", "unfinished BEGIN")
    require(stop["last_confirmed_slot"] == "1" and stop["interrupted_slot"] == "2",
            "interrupt", "lost accepted prefix")
    refuse("AFTER_INTERRUPT", recovered, third, "STOP", "unfinished BEGIN")

    for label, reason in (("WRONG_PREVIOUS", "previous book"), ("SCALED_TRANSFER", "foreign response"),
                          ("CASH", "current weights")):
        series = Example(root, work, label)
        for args in inputs[:3]:
            series.call(*args)
        if label == "WRONG_PREVIOUS":
            refuse(label, series, january, "STOP", reason, previous_sha256=series.last["nominal", "B"])
        elif label == "SCALED_TRANSFER":
            slot, pin, files = january
            scaled = fixtures.samples.scaled(root, slot, pin)
            # Удвоенный счет сохраняет веса и принимает математику R30
            evidence = work / "scale_evidence"
            evidence.mkdir()
            for name, raw in files.items():
                (evidence / name).write_bytes(raw)
            with isolated():
                matched = attempt.proof.check_math(root, slot, scaled, evidence, work/"scale_math", mode="OWN")
            require(matched["certificates"] == 4, label, "scaled control")
            def transferred(response):
                return dict(originals["4"], attempt_sha256=response["attempt_sha256"])
            row = refuse(label, series, (slot,scaled,files), "STOP", reason, 1, change=transferred)
            require(row["provenance_status"] == "STOP" and row["certificate_status"] == "NOT_RUN",
                    label, "accepted transferred proof")
        else:
            slot, _, files = january
            changed = fixtures.samples.packet(root, slot, "OWN", "CASH")
            row = refuse(label, series, (slot,changed,files), "STOP", reason, 1)
            require(row["certificate_status"] == "STOP", label, "math")
            refuse("AFTER_MATH_STOP", series, january, "STOP", reason)

    series = Example(root,work,"environment")
    series.environment["threads"]["OMP_NUM_THREADS"] = "2"
    refuse("ENVIRONMENT", series, first, "STOP", "runtime")
    series = Example(root,work,"prefix")
    series.call(*first)
    refuse("DAMAGED_PREFIX", series, second, "STOP", "prefix SHA", prefix_sha256="0"*64)
    refuse("SKIP", Example(root,work,"order"), second, "STOP", "order")
    bad = replace(first[1], inventory_sha256=second[1].inventory_sha256)
    refuse("WRONG_PIN", Example(root,work,"pin"), (first[0],bad,first[2]), "STOP", "external inventory")
    refuse("SUPPLIED_TARGETS", Example(root,work,"targets"), first, "STOP", "supplied targets", 1,
           change=lambda r: dict(r, files={**r["files"], "targets.csv": b""}))
    refuse("MISSING", Example(root,work,"missing"), first, "UNKNOWN", "missing evidence", 1,
           change=lambda r: dict(r, files={}))
    refuse("FAILED_EXIT", Example(root,work,"exit"), first, "STOP", "nonzero", 1,
           change=lambda r: dict(r, exit_code=1))
    refuse("FOREIGN_ATTEMPT", Example(root,work,"foreign"), first, "STOP", "foreign response", 1,
           change=lambda r: dict(r, attempt_sha256="b"*64))
    return results


def replay(root, work, inputs):
    checks = []
    for slot, _, _ in inputs:
        model, signal = slot["model"], slot["signal"]
        value = fixtures.samples.packet(root, slot, "REPLAY")
        result = attempt.verify(root, slot, value, fixtures.samples.archive(root, slot), work / "replay", mode="REPLAY")
        ctrl = unique(rows(root, R31 / "inputs/chain.csv"), model, signal)
        prior = unique(rows(root, PRIOR / "output/receipts.csv"), model, signal)
        require(slot["slot"] == ctrl["slot"] and ctrl["origin"] == "REPLAY" and ctrl["search"] == "NOT_RUN"
                and digest(result["decision"]) == result["decision_sha256"] == ctrl["decision_sha256"]
                and digest(result["targets"]) == prior["targets_sha256"]
                and len(coordinator.kelly.records(result["targets"])) == int(ctrl["targets"]),
                identity(slot), "REPLAY compatibility")
        checks.append(dict(slot=slot["slot"], model=model, signal=signal, targets=ctrl["targets"],
                           decision_sha256=result["decision_sha256"], status="PASS", search="NOT_RUN"))
    return checks


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    audit(root)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        inputs = cases(root)
        ok, _, replies = accepted(root, work, inputs)
        failed = negatives(root, work, inputs, replies)
        print("PASS", len(ok), "recorded steps,", len(failed), "expected refusals")
