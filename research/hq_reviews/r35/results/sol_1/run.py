"""Одна сборка кассовых интервалов R35 по архиву и прием трех отказов 28.02"""
import argparse
import csv
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
R35 = HQ / "r35"
INPUT = R35 / "inputs"
REVISION = "53c98518a37af9ea75950c8f74f1b48b94a82fbc"
R32_STEPS = HQ / "r32/results/astra/output/steps.csv"
R32_CASH = HQ / "r32/results/sol_1/output/receipts.csv"
R34_NEXT = HQ / "r34/inputs/next.csv"
R25_PILOT = HQ / "r25/pilot/nominal"
SCHEDULE = HQ / "r29/inputs/slots.csv"


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def digest(raw):
    return sha256(raw).hexdigest()


def read_table(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def index(records, *fields):
    indexed = {}
    for row in records:
        key = tuple(row[field] for field in fields)
        check(key not in indexed, f"повтор ключа {key}")
        indexed[key] = row
    return indexed


def verify_manifest(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    check(manifest["revision"] == REVISION, "другая стартовая ревизия")
    hashes = manifest["sha256"]
    check(all(str(path) in hashes for path in (
        INPUT / "kit.csv", INPUT / "handoff.sha256", SCHEDULE, R32_STEPS, R32_CASH, R34_NEXT,
    )), "неполная опись Sol 1")
    for name, expected in hashes.items():
        relative = Path(name)
        check(not relative.is_absolute() and ".." not in relative.parts, f"путь вне описи: {name}")
        path = root / relative
        check(not path.is_symlink(), f"закрепленный вход заменен ссылкой: {name}")
        check(digest(path.read_bytes()) == expected, f"SHA-256 отличается: {name}")

    official = index(read_table(root / INPUT / "kit.csv"), "path")
    handoff = {
        name: value for value, name in (
            line.split("  ", 1) for line in (root / INPUT / "handoff.sha256").read_text().splitlines()
        )
    }
    for name, expected in hashes.items():
        if (name,) in official:
            check(official[name,]["sha256"] == expected, f"расхождение с описью штаба: {name}")
        if name in handoff:
            check(handoff[name] == expected, f"расхождение с хешами передачи: {name}")


def january(root, slot, source, catalog):
    from research.hq_reviews.r26.results.sol_1 import decision
    from research.hq_reviews.r28.results.sol_1.binding import window_inputs
    from research.hq_reviews.r28.results.sol_2.assembly import inventory_bytes
    from research.hq_reviews.r29.results.sol_1 import binding as r29
    from research.hq_reviews.r29.results.sol_1.sources import rows
    from research.hq_reviews.r35.results.sol_1.feasibility import ARCHIVE, AUTHORIZATION, JAN

    model, signal = slot["model"], slot["signal"]
    check(signal == JAN and (source["model"], source["signal"], source["slot"], source["path"]) ==
          (model, signal, slot["slot"], slot["path"]) and
          (source["step_status"], source["control"], source["certificates"], source["scope"],
           source["searches"], source["authorization"], source["submission"], source["provenance_status"]) ==
          ("PASS", "MATCH", "4", "TEST_ONLY", "0", AUTHORIZATION, "STOP", "UNKNOWN"),
          f"{model}: другая квитанция R32")
    saved = catalog.nominal(catalog.forecast(model, signal))
    state, = rows(saved.files["state.csv"], decision.STATE)
    account = decision.prepare(
        state, rows(saved.files["holdings.csv"], decision.HOLDINGS), inventory_complete=True,
        inventory_as_of_utc=signal + "T23:00:00+00:00", **window_inputs(catalog, signal),
    )
    inventory = inventory_bytes(account, slot["forecast_sha256"])
    bound = r29.bind_decision(root, account, inventory, digest(inventory), mode="OWN")
    check(bound.inventory_sha256 == source["bound_sha256"], f"{model}: другая опись OWN")
    raw = (root / R25_PILOT / "decisions" / f"{model}_{signal}" / "targets.csv").read_bytes()
    report = dict(
        model=model, signal=signal, scope=ARCHIVE, authorization=AUTHORIZATION, status="PASS",
        packet_lock_sha256=digest(bound.packet.lock), targets_sha256=digest(raw), targets=raw,
    )
    return bound, report


def refusal_controls(slot, bound, report, lock_sha256, targets_sha256):
    from research.hq_reviews.r26.results.sol_1.decision import HOLDINGS, MARKS
    from research.hq_reviews.r29.results.sol_1.sources import TARGETS, rows, table
    from research.hq_reviews.r35.results.sol_1.feasibility import inspect

    records = rows(report["targets"], TARGETS)
    positions = index(rows(bound.packet.files["holdings.csv"], HOLDINGS), "security_id")
    marks = index(rows(bound.packet.files["marks.csv"], MARKS), "security_id")
    active = next(i for i, row in enumerate(records) if marks[row["security_id"],]["active"] == "1")
    exit_i = next(i for i, row in enumerate(records) if marks[row["security_id"],]["active"] == "0")
    held = int(positions[records[active]["security_id"],]["held_shares"])

    def changed(i, **fields):
        return [*records[:i], dict(records[i], **fields), *records[i + 1:]]

    cases = (
        ("unknown_quantity", changed(active, rule_status="UNKNOWN", target_shares=""), "UNKNOWN"),
        ("extra_row", [*records, dict(records[0], security_id="TEST.EXTRA")], "STOP"),
        ("missing_row", records[1:], "UNKNOWN"),
        ("duplicate_row", [*records, records[0]], "STOP"),
        ("wrong_book_row", changed(active, model="B"), "STOP"),
        ("wrong_hold", changed(active, rule_status="HOLD", target_shares=str(held + 1)), "STOP"),
        ("nonzero_exit", changed(exit_i, rule_status="CELL", target_shares="1"), "STOP"),
    )
    refusals = []
    for case, changed_rows, status in cases:
        raw = table(changed_rows, TARGETS)
        target_pin = digest(raw)
        response = dict(report, targets=raw, targets_sha256=target_pin)
        result = inspect(slot, bound, response, lock_sha256=lock_sha256, targets_sha256=target_pin)
        check((result["status"], result["step"], result["submission"]) == (status, "targets", "STOP")
              and "lower_usd" not in result, f"неверный отказ {case}")
        refusals.append(dict(case=case, fixture="JANUARY_MUTATION", **result))
    reordered = table([records[1], records[0], *records[2:]], TARGETS)
    reorder_report = dict(report, targets=reordered, targets_sha256=digest(reordered))
    checks = (
        ("reordered_rows", reorder_report, lock_sha256, targets_sha256, "targets"),
        ("wrong_book_report", dict(report, model="B"), lock_sha256, targets_sha256, "report"),
        ("wrong_external_lock", report, "0" * 64, targets_sha256, "inventory"),
        ("wrong_external_targets", report, lock_sha256, "0" * 64, "targets"),
    )
    for case, response, lock, targets, step in checks:
        result = inspect(slot, bound, response, lock_sha256=lock, targets_sha256=targets)
        check((result["status"], result["step"], result["submission"]) == ("STOP", step, "STOP")
              and "lower_usd" not in result, f"неверный отказ {case}")
        refusals.append(dict(case=case, fixture="JANUARY_MUTATION", **result))
    return refusals


def assemble(root):
    from research.hq_reviews.r26.results.astra.intake import Catalog
    from research.hq_reviews.r34.boundary import prepare
    from research.hq_reviews.r35.results.sol_1 import feasibility as f

    schedule = read_table(root / SCHEDULE)
    check(len(index(schedule, "slot")) == 72 and all(
        row["authorization"] == f.AUTHORIZATION for row in schedule
    ), "допуск или покрытие расписания изменились")
    calendar = index(schedule, "slot")
    steps = index(read_table(root / R32_STEPS), "slot")
    controls = index(read_table(root / R32_CASH), "slot")
    february = index(read_table(root / R34_NEXT), "model")
    catalog = Catalog(root)
    cash, refusals = [], []
    for model, sid in f.SLOTS[f.JAN].items():
        slot, source, control = calendar[sid,], steps[sid,], controls[sid,]
        bound, report = january(root, slot, source, catalog)
        lock, targets = source["packet_lock_sha256"], source["targets_sha256"]
        result = f.inspect(slot, bound, report, lock_sha256=lock, targets_sha256=targets)
        check(result["status"] == "PASS", f"{model}: {result.get('step')} {result.get('reason')}")
        check((control["model"], control["signal"], control["arithmetic"], control["targets_sha256"]) ==
              (model, f.JAN, "PASS", targets) and all(
            Fraction(result[name]) == Fraction(control[ref]) for name, ref in (
                ("settled_usd", "settled_usd"), ("required_full_cash_usd", "reserve_before_usd"),
                ("cash_limited_reserve_usd", "reserve_after_usd"),
            )
        ), f"{model}: денежное расхождение с квитанцией R32")
        cash.append(dict(**result, r32_cash="MATCH", provenance_status=source["provenance_status"]))
        if model == "H":
            refusals.extend(refusal_controls(slot, bound, report, lock, targets))

    for model, sid in f.SLOTS[f.FEB].items():
        slot, _, bound = prepare(model)
        ref = february[model,]
        check(slot == calendar[sid,] and (ref["slot"], ref["signal"], ref["authorization"]) ==
              (sid, f.FEB, f.AUTHORIZATION), f"{model}: расхождение передачи 28.02")
        report = dict(model=model, signal=f.FEB, scope=f.PREPARATION, authorization=f.AUTHORIZATION,
                      status="UNKNOWN", step="evidence", reason="закрепленного доказательства для 28.02 нет")
        result = f.inspect(slot, bound, report, lock_sha256=ref["packet_lock_sha256"], targets_sha256=None)
        check((result["status"], result["step"], result["submission"]) == ("UNKNOWN", "evidence", "STOP")
              and "lower_usd" not in result, f"{model}: изменен отказ без доказательства")
        refusals.append(dict(case="missing_february_evidence", fixture="PREPARED_INPUT", **result))
    return cash, refusals


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def publish_outputs(destination, tables):
    cash, refusals = tables
    fields = ("case", "fixture", "model", "signal", "slot", "scope", "authorization", "submission",
              "packet_lock_sha256", "status", "step", "reason", "security_id")
    for name, records, columns in (
        ("cash_intervals.csv", cash, tuple(cash[0])),
        ("refusals.csv", refusals, fields),
    ):
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows({
                key: "|".join(value) if isinstance(value, tuple) else value for key, value in row.items()
            } for row in records)
    write_json(destination / "report.json", dict(
        status="PASS", revision=REVISION, authorization="NOT_GRANTED", new_searches=0, new_trades=0, annual="NOT_RUN",
        january=dict(checks=len(cash), scope="ARCHIVE_TEST_ONLY", r32_cash="MATCH", provenance="UNKNOWN", submission="STOP"),
        february=dict(checks=3, scope="PREPARATION_ONLY", evidence="UNKNOWN", submission="STOP", account_through="2020-02-28"),
        controls=len(refusals) - 3,
        source_limits=dict(FE_queue="STOP", FE_payment="UNKNOWN", actual_market_execution="UNKNOWN",
                           actual_spendable_cash="UNKNOWN", S09_M2="STOP", annual_risk_M="UNKNOWN",
                           price_gaps="43 UNKNOWN", event_gates="14 STOP"),
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    options = parser.parse_args()
    root, destination = options.root.resolve(), options.destination.resolve()
    check(root == HERE.parents[4], "запусти команду из рабочей копии с этим модулем")
    sys.path.insert(0, str(root))
    os.chdir(root)
    destination.mkdir(parents=True, exist_ok=False)
    step = "input_hashes"
    try:
        verify_manifest(root)
        step = "inspect"
        tables = assemble(root)
    except (ValueError, KeyError, TypeError, OSError, ImportError, csv.Error, ArithmeticError, StopIteration) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        write_json(destination / "report.json", dict(
            status=status, revision=REVISION, step=step, detail=str(error).replace(f"{root}/", ""),
            authorization="NOT_GRANTED", submission="STOP", new_searches=0, new_trades=0, annual="NOT_RUN",
        ))
        return 1
    publish_outputs(destination, tables)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
