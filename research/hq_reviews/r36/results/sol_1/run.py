"""Одна сборка R36 Sol 1 на январском архиве и шести отказах 28.02"""
import argparse
from collections import Counter
import csv
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
INPUT = HQ / "r36/inputs"
REVISION = "73c5a22383a4743d1356a8691c8ebe6d534909bd"
CASH = INPUT / "cash.csv"
FEBRUARY = INPUT / "february.csv"
R35_REPORT = HQ / "r35/results/sol_1/output/report.json"
ORDERS = HQ / "r25/pilot/nominal/full/orders.csv"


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
    check(all(str(path) in hashes for path in (INPUT / "kit.csv", INPUT / "handoff.sha256", CASH, FEBRUARY,
                                             ORDERS, R35_REPORT)), "неполная опись Sol 1")
    for name, expected in hashes.items():
        relative = Path(name)
        check(not relative.is_absolute() and ".." not in relative.parts, f"путь вне описи: {name}")
        path = root / relative
        check(not path.is_symlink(), f"закрепленный вход заменен ссылкой: {name}")
        check(digest(path.read_bytes()) == expected, f"SHA-256 отличается: {name}")

    official = index(read_table(root / INPUT / "kit.csv"), "path")
    handoff = {
        file: value for value, file in (
            line.split("  ", 1) for line in (root / INPUT / "handoff.sha256").read_text().splitlines()
        )
    }
    for name, expected in hashes.items():
        if (name,) in official:
            check(official[name,]["sha256"] == expected, f"расхождение с описью штаба: {name}")
        if name in handoff:
            check(handoff[name] == expected, f"расхождение с хешами передачи: {name}")


def compare_archive(result, report, reference, archive):
    from research.hq_reviews.r29.results.sol_1.sources import TARGETS, rows

    model = result["model"]
    records = result["rows"]
    check([row["security_id"] for row in records] ==
          [row["security_id"] for row in rows(report["targets"], TARGETS)] and
          len(records) == int(reference["targets"]), f"{model}: отличается полный состав целей")
    actual = {row["security_id"]: row["cash_limited_signed"] for row in records if row["cash_limited_signed"]}
    expected = {key[0]: int(row["signed_order"]) for key, row in index(archive, "security_id").items()}
    check(actual.keys() == expected.keys() and len(actual) == int(reference["orders"]),
          f"{model}: отличаются ключи ненулевых количеств")
    for sid, amount in expected.items():
        check(actual[sid] == amount, f"{model}/{sid}: количество {actual[sid]} вместо {amount}")
    for got, frozen in (("settled_usd", "cash_usd"), ("required_full_cash_usd", "before_scaling_usd"),
                        ("reserve_usd", "reserve_usd"), ("unused_usd", "unused_usd")):
        check(Fraction(result[got]) == Fraction(reference[frozen]), f"{model}: расхождение {got} с контролем штаба")
    check((result["scope"], result["submission"]) == (reference["status"], reference["submission"]),
          f"{model}: изменилась область допуска")
    return len(actual)


def refusal_row(case, result, *, status, step):
    check((result["status"], result["step"], result["submission"], result["authorization"]) ==
          (status, step, "STOP", "NOT_GRANTED"), f"{result['model']}/{case}: неожиданный статус")
    check(not ({"rows", "targets", "scale", "unused_usd"} & result.keys()),
          f"{result['model']}/{case}: отказ пропустил расчет")
    return dict(case=case, **result)


def binding_controls(slot, bound, report, lock_sha256, targets_sha256):
    from research.hq_reviews.r36.results.sol_1.breakdown import breakdown

    controls = (
        ("WRONG_EXTERNAL_LOCK", report, "0" * 64, targets_sha256, "inventory"),
        ("WRONG_TARGET_BYTES", dict(report, targets=report["targets"] + b"\n"),
         lock_sha256, targets_sha256, "targets"),
        ("WRONG_MODEL", dict(report, model="B"), lock_sha256, targets_sha256, "report"),
    )
    return [
        refusal_row(case, breakdown(slot, bound, response, lock_sha256=lock, targets_sha256=targets),
                    status="STOP", step=step)
        for case, response, lock, targets, step in controls
    ]


def assemble(root):
    from research.hq_reviews.r26.results.astra.intake import Catalog
    from research.hq_reviews.r34.boundary import prepare
    from research.hq_reviews.r35.results.sol_1 import feasibility as f, run as r35
    from research.hq_reviews.r36.results.sol_1.breakdown import breakdown

    calendar = index(read_table(root / r35.SCHEDULE), "slot")
    check(len(calendar) == 72 and all(row["authorization"] == f.AUTHORIZATION for row in calendar.values()),
          "изменился допуск расписания")
    january = index(read_table(root / r35.R32_STEPS), "slot")
    frozen = index(read_table(root / CASH), "model", "signal")
    feb_cases = index(read_table(root / FEBRUARY), "model", "signal", "input_case")
    feb_pins = index(read_table(root / r35.R34_NEXT), "model", "signal")
    archive = [row for row in read_table(root / ORDERS) if row["signal"] == f.JAN]
    catalog = Catalog(root)
    lines, summaries, refusals = [], [], []
    check(frozen.keys() == {(model, f.JAN) for model in f.SLOTS[f.JAN]}, "другое покрытие денежного контроля")
    for model, sid in f.SLOTS[f.JAN].items():
        slot, source = calendar[sid,], january[sid,]
        bound, report = r35.january(root, slot, source, catalog)
        lock_sha, targets_sha = source["packet_lock_sha256"], source["targets_sha256"]
        result = breakdown(slot, bound, report, lock_sha256=lock_sha, targets_sha256=targets_sha)
        check(result["status"] == "PASS", f"{model}: {result.get('step')} {result.get('reason')}")
        control = frozen[model, f.JAN]
        saved = [row for row in archive if row["model"] == model]
        check(all(row["execution"] == slot["execution"] for row in saved), f"{model}: другая сессия архива")
        count = compare_archive(result, report, control, saved)
        records = result.pop("rows")
        kinds = Counter(row["action"] for row in records)
        summaries.append(dict(
            **result, targets=len(records), nonzero=count, buy_rows=kinds["BUY"], sell_rows=kinds["SELL"],
            hold_rows=kinds["HOLD"], exit_rows=kinds["EXIT"], unchanged_rows=kinds["UNCHANGED"],
            one_more_affordable=sum(row["one_more_affordable"] is True for row in records), archive="MATCH",
        ))
        for row in records:
            lines.append(dict(model=model, signal=f.JAN, slot=sid, scope=f.ARCHIVE,
                              authorization=f.AUTHORIZATION, submission="STOP", **row))
        if model == "H":
            refusals.extend(binding_controls(slot, bound, report, lock_sha, targets_sha))
    check((len(lines), sum(row["nonzero"] for row in summaries), len(archive)) == (58, 34, 34),
          "другое покрытие целей или архива")
    reasons = {
        "MISSING": "закрепленного доказательства для 28.02 нет",
        "JANUARY": "архивное доказательство относится к другому сигналу",
    }
    check(feb_cases.keys() == {(model, f.FEB, case) for model in f.SLOTS[f.FEB] for case in reasons},
          "другое покрытие отказов 28.02")
    for model, sid in f.SLOTS[f.FEB].items():
        slot, _, bound = prepare(model)
        pin = feb_pins[model, f.FEB]
        check(slot == calendar[sid,] and (pin["slot"], pin["authorization"]) == (sid, f.AUTHORIZATION),
              f"{model}: другая передача 28.02")
        for case, reason in reasons.items():
            source = feb_cases[model, f.FEB, case]
            report = dict(model=model, signal=f.FEB, scope=f.PREPARATION, authorization=source["authorization"],
                          status=source["evidence"], step=source["step"], reason=reason)
            result = breakdown(slot, bound, report, lock_sha256=pin["packet_lock_sha256"], targets_sha256=None)
            refusals.append(refusal_row(case, result, status=source["consumer"], step=source["step"]))
    return lines, summaries, refusals


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def publish_outputs(root, destination, tables):
    lines, summaries, refusals = tables
    refused_fields = ("case", "model", "signal", "slot", "scope", "authorization", "submission",
                      "status", "step", "reason", "packet_lock_sha256", "security_id")
    for name, records, fields in (
        ("breakdown.csv", lines, tuple(lines[0])),
        ("summary.csv", summaries, tuple(summaries[0])),
        ("refusals.csv", refusals, refused_fields),
    ):
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    limits = json.loads((root / R35_REPORT).read_bytes())["source_limits"]
    write_json(destination / "report.json", dict(
        status="PASS", revision=REVISION, authorization="NOT_GRANTED", new_searches=0, new_trades=0, annual="NOT_RUN",
        january=dict(scope="ARCHIVE_TEST_ONLY", books=len(summaries), keys=len(lines),
                     nonzero=sum(row["nonzero"] for row in summaries), archive="MATCH",
                     provenance="UNKNOWN", submission="STOP"),
        february=dict(account_through="2020-02-28", scope="PREPARATION_ONLY", refusals=6,
                      quantities_issued=0, evidence="UNKNOWN", submission="STOP"),
        binding_controls=3, source_limits=limits,
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    root, destination = args.root.resolve(), args.destination.resolve()
    check(root == HERE.parents[4], "запусти команду из рабочей копии с этим модулем")
    sys.path.insert(0, str(root))
    os.chdir(root)
    destination.mkdir(parents=True, exist_ok=False)
    step = "input_hashes"
    try:
        verify_manifest(root)
        step = "breakdown"
        tables = assemble(root)
    except (ValueError, KeyError, TypeError, OSError, ImportError, csv.Error, ArithmeticError, StopIteration) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        write_json(destination / "report.json", dict(
            status=status, revision=REVISION, step=step, detail=str(error).replace(f"{root}/", ""),
            authorization="NOT_GRANTED", submission="STOP", new_searches=0, new_trades=0, annual="NOT_RUN",
        ))
        return 1
    publish_outputs(root, destination, tables)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
