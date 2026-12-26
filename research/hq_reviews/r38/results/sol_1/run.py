"""Кассовый интерфейс и условные запасы по ограничениям R25"""
import argparse
import csv
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
INPUT = HQ / "r38/inputs"
REVISION = "3e5ac754a588a6dd84d378be79d488fc7c577497"
R32_STEPS = HQ / "r32/results/astra/output/steps.csv"
LIMITS = HQ / "r35/inputs/limits.csv"
R37 = HQ / "r37/results/sol_1/output"
JAN, FEB = "2020-01-31", "2020-02-28"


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
    # Исходный ROADMAP сверяется со стартовым коммитом при приемке штаба
    hashes = {name: pin for name, pin in manifest["sha256"].items() if name != "ROADMAP.md"}
    check(all(str(path) in hashes for path in (
        INPUT / "kit.csv", INPUT / "handoff.sha256", INPUT / "short.json", LIMITS, R32_STEPS,
        HQ / "r38/prepare_short.py", R37 / "report.json",
    )), "неполная опись Sol 1")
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


def january_fixture(root, unused_directory):
    from research.hq_reviews.r37.bridge import archive
    from research.hq_reviews.r37.results.sol_2.process_call import PreparedCall

    model = "M"
    slot, bound, receipt, _ = archive(model)
    ref = index(read_table(root / R32_STEPS), "slot")[slot["slot"],]
    lock, targets = ref["packet_lock_sha256"], ref["targets_sha256"]
    job = receipt["job"]
    if not isinstance(job, dict):
        raise ValueError("нет описи январского контроля")
    check(job == dict(slot=slot["slot"], model=model, signal=JAN, packet_lock_sha256=lock)
          and (receipt["scope"], receipt["status"], ref["step_status"]) == ("ARCHIVE_TEST_ONLY", "PASS", "PASS"),
          "другая опись января")
    files = bound.packet.files
    hashes = {name: digest(raw) for name, raw in files.items()}
    manifest = {f"input/{name}": (len(raw), hashes[name]) for name, raw in files.items()}
    call = PreparedCall(slot, bound, job, unused_directory, dict(input_sha256=hashes), manifest, b"")
    raw = (root / HQ / f"r25/pilot/nominal/decisions/{model}_{JAN}/targets.csv").read_bytes()
    return call, raw, lock, targets


def check_january(root, fixture):
    from research.hq_reviews.r38.results.sol_1.funds import diagnose

    call, raw, lock, targets = fixture
    result = diagnose(call, raw, lock_sha256=lock, targets_sha256=targets)
    model = result["model"]
    reference = index(read_table(root / R37 / "summary.csv"), "model", "signal")[model, JAN]
    prior_rows = [row for row in read_table(root / R37 / "breakdown.csv")
                  if (row["model"], row["signal"]) == (model, JAN)]
    recorded = result["rows"]
    check((result["status"], result["submission"], len(recorded)) == ("PASS", "STOP", 20),
          "другое покрытие январского контроля")
    check([{key: "" if value is None else str(value) for key, value in row.items()} for row in recorded] ==
          [{key: row[key] for key in recorded[0]} for row in prior_rows], "январские строки отличаются от R37")
    fields = ("scale", "settled_usd", "required_full_cash_usd", "reserve_usd", "unused_usd",
              "discarded_buy_usd", "surplus_usd")
    check(all(Fraction(result[name]) == Fraction(reference[name]) for name in fields),
          "январская касса отличается от R37")
    return dict(model=model, signal=JAN, scope="ARCHIVE_TEST_ONLY", status="PASS", submission="STOP",
                packet_lock_sha256=lock, targets_sha256=targets, keys=len(recorded),
                nonzero=sum(row["cash_limited_signed"] != 0 for row in recorded), **{name: result[name] for name in fields})


def checked_refusal(call, raw, lock, targets, case, expected):
    from research.hq_reviews.r38.results.sol_1.funds import diagnose

    try:
        diagnose(call, raw, lock_sha256=lock, targets_sha256=targets)
    except ValueError as error:
        status, reason = getattr(error, "status", "STOP"), str(error)
    else:
        raise ValueError(f"{call.slot['model']}/{case}: выдана диагностика")
    check(status == expected, f"{call.slot['model']}/{case}: статус {status} вместо {expected}")
    return dict(model=call.slot["model"], signal=call.slot["signal"], slot=call.slot["slot"], case=case,
                status=status, submission="STOP", reason=reason, packet_lock_sha256=lock)


def assemble(root, work):
    from research.hq_reviews.r38.prepare_short import checked
    from research.hq_reviews.r38.results.sol_1 import exit_margins, funds

    calls = checked(work)
    short = json.loads((root / INPUT / "short.json").read_bytes())
    jobs = index(short["jobs"], "model")
    check(tuple(calls) == ("H", "B", "M") and (short["authorization"], short["available_searches"],
          short["submission"]) == ("NOT_GRANTED", 0, "STOP"), "другой порядок или допуск")
    check(sum(len(call.files) for call in calls.values()) == 39 and
          sum(len(job["cases"]) for job in short["jobs"]) == 12, "другое покрытие подготовки")
    limits = read_table(root / LIMITS)
    check(len(index(limits, "model", "signal", "security_id")) == 11 and
          all(row["signal"] == FEB and row["model"] in calls for row in limits), "другая опись 11 выходов")
    fixture = january_fixture(root, work / "archive-M")
    january = check_january(root, fixture)
    _, foreign, _, foreign_sha = fixture

    summaries, issues, thresholds, refused = [], [], [], []
    for model, call in calls.items():
        lock = jobs[model,]["packet_lock_sha256"]
        packet, active = funds.verify_state(call, lock)
        check((packet.model, packet.signal, len(active)) == (model, FEB, 16), "другой ключ счета 28.02")
        group = [row for row in limits if row["model"] == model]
        books, keys, equality = exit_margins.assess(packet, active, group)
        summaries.extend(books)
        issues.extend(keys)
        thresholds.extend(equality)
        refused.append(checked_refusal(call, None, lock, None, "MISSING", "UNKNOWN"))
        refused.append(checked_refusal(call, foreign, lock, foreign_sha, "FOREIGN_JANUARY", "STOP"))
    check((len(summaries), len(issues), len(thresholds), len(refused)) == (9, 177, 62, 6), "другое покрытие R38")
    return summaries, issues, thresholds, refused, [january]


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def publish_outputs(root, destination, tables):
    from research.hq_reviews.r26.results.sol_2.month_ledger import text

    summaries, issues, thresholds, refused, january = tables
    for name, records in (
        ("scenarios.csv", summaries), ("issues.csv", issues), ("thresholds.csv", thresholds),
        ("refusals.csv", refused), ("january_check.csv", january),
    ):
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({
                key: "|".join(value) if isinstance(value, tuple) else text(value) for key, value in row.items()
            } for row in records)
    limits = json.loads((root / R37 / "report.json").read_bytes())["source_limits"]
    write_json(destination / "report.json", dict(
        status="PASS", revision=REVISION, authorization="NOT_GRANTED", new_searches=0, new_trades=0, annual="NOT_RUN",
        january=dict(model="M", scope="ARCHIVE_TEST_ONLY", r37="MATCH", submission="STOP"),
        february=dict(account_through=FEB, scope="PREPARATION_ONLY", refusals=len(refused), quantities_issued=0,
                      prepared_files=39, prepared_cases=12, evidence="UNKNOWN", submission="STOP"),
        conditional_exit=dict(cases=len(summaries), issue_rows=len(issues), thresholds=len(thresholds),
                              reachable=sum(row["reachable"] for row in thresholds)),
        source_limits=limits,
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
    with TemporaryDirectory(prefix="r38-sol1-") as directory:
        try:
            verify_manifest(root)
            step = "diagnostics"
            tables = assemble(root, Path(directory) / "prepared")
        except (ValueError, KeyError, TypeError, OSError, ImportError, csv.Error, ArithmeticError, StopIteration) as error:
            status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
            write_json(destination / "report.json", dict(
                status=status, revision=REVISION, step=step,
                detail=str(error).replace(f"{root}/", "").replace(directory, "work"),
                authorization="NOT_GRANTED", submission="STOP", new_searches=0, new_trades=0, annual="NOT_RUN",
            ))
            return 1
    publish_outputs(root, destination, tables)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
