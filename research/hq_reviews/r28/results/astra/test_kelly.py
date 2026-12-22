"""Авторские проверки на независимых счетах и на испорченных входах"""
from dataclasses import replace
from fractions import Fraction
import json
from pathlib import Path
import sys
import tempfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r28.results.astra import examples, kelly
from research.hq_reviews.r28.results.astra.kelly import (
    ROLE, PinnedPacket, Refusal, digest, intake, pinned, records, require,
)
from research.hq_reviews.r27.results.astra.sources import NOMINAL


def changed(pin, **files):
    """Имитируем плохого поставщика с согласованными внутренними хешами, сохраняя внешний"""
    data = {**pin.packet.files, **files}
    inv, lock = json.loads(pin.inventory), json.loads(pin.packet.lock)
    inv["hashes"] = lock["hashes"] = {n: digest(v) for n, v in data.items()}
    packet = replace(pin.packet, files=data, lock=intake.encode(lock))
    return replace(pin, packet=packet, inventory=intake.encode(inv))


def malformed(pin, **files):
    """Только отрицательные тесты содержимого с заведомо неверным источником"""
    bad = changed(pin, **files)
    return replace(bad, inventory_sha256=digest(bad.inventory))


def tests(source, folder):
    root, results = source.root, []
    cases = examples.fixtures(source)
    t = "2020-02-28"
    h, b = [examples.issue(source, cases[m, t]) for m in ("H", "B")]

    def attempt(name, value, expected, reason="", *, evidence=None, size=None, issue=None):
        target = folder / name
        packet = value.packet if isinstance(value, PinnedPacket) else value
        key = packet.model, packet.signal
        stage = "verify" if evidence is not None else "prepare"
        try:
            if stage == "verify":
                kelly.verify(root, value, evidence, target)
            else:
                plan = kelly.prepare(root, value, target)
                require(plan["positions"] == size and plan["searches"] == 0 and len(plan["modes"]) == 4
                        and plan["hashes"] == {n: digest(data) for n, data in packet.files.items()},
                        key, "test", name+" state or modes")
        except Refusal as exc:
            require(exc.status == expected and exc.key[:2] == key and reason in exc.reason
                    and (issue is None or exc.key[2:] == (issue,)) and not target.exists(),
                    key, "test", name+" "+str(exc))
            action, observed, detail = exc.action, exc.status, exc.reason
        else:
            require(expected == "PASS" and stage == "prepare" and not (target / "evidence").exists(),
                    key, "test", name+" unexpected acceptance")
            action, observed, detail = stage, "PASS", f"{size} positions"
        results.append(dict(case=name, model=key[0], signal=key[1], security_id=issue or "",
                            action=action, expected=expected, observed=observed, reason=detail, test_status="PASS"))

    other = json.loads(pinned(root, ROLE / "other_cases.json"))
    require([c["state"]["model"] for c in other] == ["H", "B"], "cases", "test", "coverage")
    for case in other:
        pin = examples.issue(source, case)
        attempt("active_two_exits_queues_"+pin.packet.model, pin, "PASS", size=18)
    attempt("bare_empty", source.packet("H", t), "PASS", size=16)
    attempt("bare_nonempty", h.packet, "STOP", "independent manifest")
    jan = source.packet("H", "2020-01-31")
    tampered = jan.files["holdings.csv"].replace(b",148,50.79", b",149,50.79")
    attempt("bare_changed_nominal", replace(jan, files={**jan.files, "holdings.csv": tampered}),
            "STOP", "holdings.csv mismatch")

    held = records(h.packet.files["holdings.csv"])
    state, = records(h.packet.files["state.csv"])
    marks = records(h.packet.files["marks.csv"])
    exit_id = held[-1]["security_id"]
    # Согласуем и NAV при замене 7 на 8, чтобы отказ зависел именно от внешнего свидетельства
    nav = Fraction(state["nav_usd"]) + Fraction(held[-1]["mark_usd"])
    forged = changed(h, **{"holdings.csv": intake.table(held[:-1]+[dict(held[-1], held_shares="8")], intake.HELD),
                           "state.csv": intake.table([dict(state, nav_usd=str(nav))], intake.STATE)})
    attempt("forged_position_nav_inventory", forged, "STOP", "external SHA-256")
    attempt("forged_files_old_inventory", replace(h, packet=forged.packet), "STOP", "holdings.csv SHA-256")
    attempt("other_book", replace(h, packet=b.packet), "STOP", "book or signal")
    attempt("other_signal", replace(h, packet=replace(h.packet, signal="2020-03-31")), "STOP", "book or signal")
    attempt("foreign_state", malformed(h, **{"state.csv": b.packet.files["state.csv"]}), "STOP", "book or signal")
    attempt("foreign_forecast", malformed(h, **{"forecast.json": b.packet.files["forecast.json"]}), "STOP", "R26")
    attempt("foreign_matrices", replace(h, packet=replace(h.packet, matrices=b.packet.matrices)), "STOP", "matrix")
    attempt("replaced_lock", replace(h, packet=replace(h.packet, lock=b.packet.lock)), "STOP", "manifest")
    attempt("extra_file", malformed(h, extra=b""), "STOP", "file set")
    incomplete = intake.encode(dict(json.loads(h.inventory), complete=False))
    attempt("incomplete", replace(h, inventory=incomplete, inventory_sha256=digest(incomplete)),
            "UNKNOWN", "incomplete inventory")
    attempt("bad_nav", malformed(h, **{"state.csv": intake.table([dict(state, nav_usd="100311.72")], intake.STATE)}),
            "STOP", "NAV")
    attempt("missing_exit_mark", malformed(h, **{"marks.csv": intake.table(marks[:-1], intake.MARKS)}),
            "UNKNOWN", "missing marks", issue=exit_id)
    attempt("wrong_price", malformed(h, **{"marks.csv": intake.table(
        marks[:-1]+[dict(marks[-1], mark_usd="1")], intake.MARKS)}), "STOP", "mismatch marks", issue=exit_id)

    def holdings(rows):
        return malformed(h, **{"holdings.csv": intake.table(rows, intake.HELD)})

    attempt("missing_active_zero", holdings(held[1:]), "UNKNOWN", "missing holdings", issue=held[0]["security_id"])
    attempt("duplicate_exit", holdings(held+[held[-1]]), "STOP", "повтор", issue=exit_id)
    attempt("zero_exit", malformed(h, **{
        "holdings.csv": intake.table(held[:-1]+[dict(held[-1], held_shares="0")], intake.HELD),
        "state.csv": intake.table([dict(state, nav_usd="100000")], intake.STATE),
        "marks.csv": intake.table(marks[:-1], intake.MARKS)}), "STOP", "composition")
    attempt("fractional_exit", holdings(held[:-1]+[dict(held[-1], held_shares="7/2")]),
            "STOP", "целым", issue=exit_id)
    nov = examples.issue(source, cases["H", "2020-11-30"])
    last = records(nov.packet.files["holdings.csv"])
    sid = "CUSIP.717081103"
    last.append(dict(last[-1], security_id=sid, held_shares="1", mark_usd=""))
    attempt("unconfirmed_source_price", malformed(nov, **{"holdings.csv": intake.table(last, intake.HELD)}),
            "UNKNOWN", "не допущена", issue=sid)
    archive = NOMINAL / "decisions/H_2020-01-31"
    for name in kelly.legacy.EVIDENCE:
        source.read(archive / name)
    attempt("old_proof_other_state", h, "STOP", "source binding", evidence=root / archive)
    attempt("bad_pin_before_proof", forged, "STOP", "external SHA-256", evidence=root / archive)
    return results


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        print("PASS", len(tests(kelly.Sources(sys.argv[1]), Path(work))))
