"""Авторские проверки изолированных входов, отказов и порядка программы"""
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r29.results.astra import coordinator as c
from research.hq_reviews.r29.results.astra.contract import (
    ARCHIVE, Calendar, Refusal, Schedule, digest, identity, require,
)
from research.hq_reviews.r29.results.astra.samples import sample


def reject(call, expected, reason="", target=None):
    try:
        call()
    except Refusal as exc:
        require(exc.status == expected and reason in exc.reason and (target is None or not target.exists()),
                exc.key, "unexpected refusal or output "+str(exc))
        return exc
    raise Refusal("test", "unexpected acceptance "+reason)


def malformed(pin, **files):
    """Отрицательный тест самих данных при согласованных хешах поставщика"""
    files = {**pin.packet.files, **files}
    hashes = {k: digest(v) for k, v in files.items()}
    raw = c.intake.encode(dict(json.loads(pin.inventory), hashes=hashes))
    lock = c.intake.encode(dict(json.loads(pin.packet.lock), hashes=hashes))
    return c.adapter.PinnedPacket(replace(pin.packet, files=files, lock=lock), raw, digest(raw))


def tests(root, work):
    slots = Calendar(root).slots
    results = []

    def report(name, slot, observed, reason):
        results.append(dict(case=name, path=slot["path"], slot=slot["slot"], model=slot["model"],
                            signal=slot["signal"], observed=observed, reason=reason, test_status="PASS"))

    def fail(name, slot, fn, reason, status="STOP", target=None):
        exc = reject(fn, status, reason, target)
        report(name, slot, exc.status, exc.reason)
        return exc

    a, b, m, jan = slots[:4]
    seq = Schedule(root)
    seq.step(a, None)
    first = fail("order", m, lambda: seq.step(m, None), "order")
    frozen = fail("after_error", b, lambda: seq.step(b, None), "order")
    require(seq.count == 1 and frozen is first, "order", "changed first failure")
    seq = Schedule(root)
    seq.step(a, None)
    fail("duplicate", a, lambda: seq.step(a, None), "repeated")
    fail("truncated", a, Schedule(root).finish, "truncated")
    fail("string_schema", a, lambda: Schedule(root).step(dict(a, slot=1), None), "CSV strings")
    fail("edited_authorization", a, lambda: Schedule(root).step(dict(a, authorization="GRANTED"), None), "HQ")
    fail("edited_forecast", a, lambda: Schedule(root).step(dict(a, forecast_sha256=b["forecast_sha256"]), None), "HQ")
    seq = Schedule(root)
    for row in slots[:3]:
        seq.step(row, None)
    fail("wrong_book", jan, lambda: seq.step(jan, identity(b)), "previous")
    seq = Schedule(root)
    for row in slots[:39]:
        previous = identity(slots[int(row["previous_slot"])-1]) if row["previous_slot"] else None
        seq.step(row, previous)
    require(a["forecast_sha256"] == slots[36]["forecast_sha256"], "path", "control")
    fail("cross_path_same_forecast", slots[39], lambda: seq.step(slots[39], identity(a)), "previous")
    for row in (a, m, slots[36], slots[38]):
        with patch("subprocess.Popen", side_effect=AssertionError("process created")) as proc:
            fail("zero_budget_"+row["slot"], row, lambda: c.launch(root, dict(row, authorization="GRANTED")),
                 "NOT_GRANTED")
            proc.assert_not_called()

    pin = sample(root, jan, "SHARE")
    archive = sample(root, jan, archive=True)
    target = work / "refused"

    def bad(name, value, reason, status="STOP", row=jan, mode="OWN"):
        fail(name, row, lambda: c.prepare(root, row, value, target, mode=mode), reason, status, target)

    bad("missing_mode", pin, "mode", mode=None)
    bad("bare_packet", pin.packet, "PinnedPacket")
    bad("other_signal", pin, "inventory book", row=a)
    bad("other_model", pin, "inventory book", row=slots[4])
    bad("archive_on_zero", archive, "archive scope", row=slots[39], mode="REPLAY")
    bad("missing_pin", replace(pin, inventory_sha256=""), "no external", "UNKNOWN")
    bad("old_external_hash", replace(pin, inventory_sha256=archive.inventory_sha256), "external inventory")
    bad("old_lock", replace(pin, packet=replace(pin.packet, lock=archive.packet.lock)), "packet lock")
    bad("wrong_matrix", replace(pin, packet=replace(pin.packet, matrices={})), "matrices")
    bad("wrong_forecast", malformed(pin, **{"forecast.json": b"{}"}), "forecast")
    bad("wrong_nav", malformed(pin, **{"state.csv": archive.packet.files["state.csv"]}), "NAV")
    held = c.kelly.records(pin.packet.files["holdings.csv"])
    zero = next(x for x in held if x["held_shares"] == "0")
    bad("missing_position", malformed(pin, **{"holdings.csv": c.intake.table(
        [r for r in held if r != zero], c.intake.HELD)}),
        "missing holdings", "UNKNOWN")
    marks = c.kelly.records(pin.packet.files["marks.csv"])
    bad("missing_mark", malformed(pin, **{"marks.csv": c.intake.table(marks[:-1], c.intake.MARKS)}),
        "missing marks", "UNKNOWN")
    bad("foreign_mark", malformed(pin, **{"marks.csv": c.intake.table(
        marks[:-1]+[dict(marks[-1], mark_usd="1")], c.intake.MARKS)}), "mismatch marks")
    raw = c.intake.encode(dict(json.loads(pin.inventory), complete=False))
    bad("incomplete", replace(pin, inventory=raw, inventory_sha256=digest(raw)), "incomplete", "UNKNOWN")
    fail("wrong_archive_proof", jan, lambda: c.verify(root, jan, archive,
         root / ARCHIVE / "decisions/H_2019-12-31", target, mode="REPLAY"), "archived evidence", target=target)
    seq = Schedule(root)
    fail("packet_stops_sequence", a, lambda: seq.step(a, None, packet=pin, work=target, mode="OWN"),
         "inventory book", target=target)
    fail("retry_after_packet_error", a, lambda: seq.step(a, None), "inventory book")
    require(seq.count == 0, "packet", "invalid prefix")

    # Независимые состояния, не продолжение решения предыдущего месяца
    for row in (*slots[:3], *slots[42:45]):
        value = sample(root, row)
        name = "own_"+row["slot"]
        plan = c.prepare(root, row, value, work / name, mode="OWN")
        size = 16 if row["signal"] == "2019-12-31" else 17
        require(plan["positions"] == size and plan["searches"] == 0 and plan["path"] == row["path"]
                and plan["inventory_sha256"] == value.inventory_sha256, name, "wrong OWN state")
        report(name, row, "PASS", f"{size} positions")
        if size == 17:
            fail("nonempty_no_evidence_"+row["model"], row,
                 lambda: c.verify(root, row, value, None, target, mode="OWN"), "no evidence", "UNKNOWN", target)
    return results


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        print("PASS", len(tests(Path(sys.argv[1]), Path(work))))
