"""Архивная сверка R37 Sol 1 и проверка отказов на 28.02"""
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
INPUT = HQ / "r37/inputs"
REVISION = "21f61fcf5271fe62abe34446c24a3c3bba9763ec"
R32_STEPS = HQ / "r32/results/astra/output/steps.csv"
PILOT = HQ / "r25/pilot/nominal"
SCHEDULE = HQ / "r29/inputs/slots.csv"
R36 = HQ / "r36"
R36_OUT = R36 / "results/sol_1/output"
COMMANDS = HQ / "r34/results/astra/output/commands.json"
ROUNDING = INPUT / "rounding.csv"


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
    # ROADMAP описывает задание на исходной ревизии и меняется при приемке штаба
    hashes = {name: pin for name, pin in manifest["sha256"].items() if name != "ROADMAP.md"}
    check(all(str(path) in hashes for path in (
        INPUT / "kit.csv", INPUT / "handoff.sha256", INPUT / "archive.json", ROUNDING, R32_STEPS, COMMANDS,
        R36_OUT / "breakdown.csv", R36 / "inputs/attempt.json", R36 / "inputs/workspaces.csv",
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


def refusal_row(case, result, *, status, step):
    check((result["status"], result["step"], result["submission"], result["authorization"]) ==
          (status, step, "STOP", "NOT_GRANTED"), f"{result['model']}/{case}: неожиданный статус")
    check(not ({"rows", "targets", "scale", "unused_usd", "additions"} & result.keys()),
          f"{result['model']}/{case}: отказ пропустил расчет")
    return dict(case=case, **result)


def binding_controls(slot, bound, report, lock_sha256, targets_sha256):
    from research.hq_reviews.r37.results.sol_1.allocation import analyze

    header, first, second, *rest = report["targets"].splitlines(keepends=True)
    reordered = b"".join((header, second, first, *rest))
    self_signed = dict(report, targets=reordered, targets_sha256=digest(reordered))
    cases = (
        ("WRONG_EXTERNAL_LOCK", report, "0" * 64, "inventory"),
        ("SELF_SIGNED_REORDER", self_signed, lock_sha256, "targets"),
        ("WRONG_MODEL", dict(report, model="B"), lock_sha256, "report"),
    )
    return [
        refusal_row(case, analyze(slot, bound, response, lock_sha256=lock, targets_sha256=targets_sha256),
                    status="STOP", step=step)
        for case, response, lock, step in cases
    ]


def january(root, calendar):
    from research.hq_reviews.r29.results.sol_1.sources import TARGETS, rows
    from research.hq_reviews.r35.results.sol_1 import feasibility as f
    from research.hq_reviews.r37.bridge import archive
    from research.hq_reviews.r37.results.sol_1.allocation import analyze

    reference = index(read_table(root / R32_STEPS), "slot")
    lines, summaries, additions, refusals = [], [], [], []
    for model, sid in f.SLOTS[f.JAN].items():
        slot, bound, receipt, _ = archive(model)
        record = reference[sid,]
        check(slot == calendar[sid,] and (record["model"], record["signal"], record["step_status"],
              record["control"], record["submission"], record["provenance_status"]) ==
              (model, f.JAN, "PASS", "MATCH", "STOP", "UNKNOWN"), f"{model}: другая квитанция R32")
        lock, targets = record["packet_lock_sha256"], record["targets_sha256"]
        job = receipt["job"]
        check(job == dict(slot=sid, model=model, signal=f.JAN, packet_lock_sha256=lock)
              and (receipt["status"], receipt["scope"]) == ("PASS", f.ARCHIVE), f"{model}: другой архивный вход")

        raw = (root / PILOT / "decisions" / f"{model}_{f.JAN}" / "targets.csv").read_bytes()
        report = dict(model=model, signal=f.JAN, scope=f.ARCHIVE, authorization=f.AUTHORIZATION, status="PASS",
                      packet_lock_sha256=lock, targets_sha256=digest(raw), targets=raw)
        result = analyze(slot, bound, report, lock_sha256=lock, targets_sha256=targets)
        check(result["status"] == "PASS", f"{model}: {result.get('step')} {result.get('reason')}")
        records = result.pop("rows")
        bounds = result.pop("additions")
        targets_rows = rows(raw, TARGETS)
        check([r["security_id"] for r in records] == [r["security_id"] for r in targets_rows],
              f"{model}: порядок диагностики отличается от зафиксированной таблицы")
        summaries.append(dict(
            **result, targets=len(records), positive_targets=sum(int(row["target_shares"]) > 0 for row in targets_rows),
            nonzero=sum(row["cash_limited_signed"] != 0 for row in records),
            purchases=sum(row["action"] == "BUY" for row in records),
            individual_count=sum(row["one_more_affordable"] is True for row in records),
        ))
        additions.append(dict(model=model, signal=f.JAN, slot=sid, scope=f.ARCHIVE,
                              authorization=f.AUTHORIZATION, submission="STOP", **bounds))
        for row in records:
            lines.append(dict(model=model, signal=f.JAN, slot=sid, scope=f.ARCHIVE,
                              authorization=f.AUTHORIZATION, submission="STOP", **row))
        if model == "H":
            refusals.extend(binding_controls(slot, bound, report, lock, targets))
    return lines, summaries, additions, refusals


def compare_archive(root, lines, summaries, additions):
    def csv_row(record):
        return {key: "" if value is None else str(value) for key, value in record.items()}

    previous_rows = read_table(root / R36_OUT / "breakdown.csv")
    check([csv_row(row) for row in lines] == previous_rows, "расхождение строк с принятой диагностикой R36")
    cash = index(read_table(root / R36_OUT / "summary.csv"), "model", "signal")
    rounding = index(read_table(root / ROUNDING), "model", "signal")
    check((len(lines), sum(row["positive_targets"] for row in summaries),
           sum(row["nonzero"] for row in summaries)) == (58, 30, 34), "другое покрытие января")
    for row, bound in zip(summaries, additions, strict=True):
        key = row["model"], row["signal"]
        source, ref = cash[key], rounding[key]
        for field in ("scale", "settled_usd", "required_full_cash_usd", "reserve_usd", "unused_usd",
                      "discarded_buy_usd", "surplus_usd"):
            check(Fraction(row[field]) == Fraction(source[field]), f"{key}: расхождение {field} с R36")
        for actual, expected in (("targets", "targets"), ("nonzero", "orders"), ("purchases", "purchases"),
                                 ("individual_count", "individual_count"), ("unused_usd", "unspent_usd"),
                                 ("discarded_buy_usd", "fractional_usd")):
            check(Fraction(row[actual]) == Fraction(ref[expected]), f"{key}: денежный контроль {actual}")
        all_units = Fraction(bound["all_units_usd"])
        budget = Fraction(bound["budget_usd"])
        check(bound["eligible"] == 7 and all_units == Fraction(ref["all_seven_usd"])
              and all_units - budget == Fraction(ref["shortfall_usd"]), f"{key}: расход семи добавок")
        check(Fraction(bound["cheapest_usd"]) <= Fraction(bound["dearest_usd"]) <= budget <
              Fraction(bound["next_size_min_usd"]), f"{key}: граница числа добавок")


def workspace_pin(slot, bound, job, command, manifest):
    from research.hq_reviews.r34.results.astra.preflight import encode

    model, sid = slot["model"], slot["slot"]
    packet = bound.packet
    files = index(manifest, "path")
    actual_input = {name: digest(raw) for name, raw in packet.files.items()}
    codes = command["files_sha256"]
    hashes = {**codes, **{f"input/{name}": sha for name, sha in actual_input.items()}}
    check((job["model"], job["slot"], job["signal"]) == (model, sid, slot["signal"]) and
          command["authorization"] == "NOT_GRANTED" and command["executed"] is False and
          command["packet_lock_sha256"] == job["packet_lock_sha256"] == digest(packet.lock),
          f"{model}: расхождение ключа команды или описи")
    check(actual_input == command["input_sha256"] and hashes == {name: row["sha256"] for (name,), row in files.items()}
          and all(int(files[f"input/{name}",]["size"]) == len(raw) for name, raw in packet.files.items()),
          f"{model}: расхождение описи рабочей папки")
    check(digest(encode(hashes)) == job["workspace_sha256"] and
          digest(encode(command)) == job["command_sha256"], f"{model}: SHA-256 команды или рабочей папки")


def february(root, calendar):
    from research.hq_reviews.r34.boundary import prepare
    from research.hq_reviews.r35.results.sol_1 import feasibility as f
    from research.hq_reviews.r37.results.sol_1.allocation import analyze

    attempt = json.loads((root / R36 / "inputs/attempt.json").read_bytes())
    commands = json.loads((root / COMMANDS).read_bytes())
    workspaces = read_table(root / R36 / "inputs/workspaces.csv")
    source = index(read_table(root / R36 / "inputs/february.csv"), "model", "signal", "input_case")
    check((attempt["authorization"], attempt["submission"], attempt["records"]) ==
          (f.AUTHORIZATION, "STOP", []) and [job["model"] for job in attempt["jobs"]] == list("HBM")
          and attempt["available_searches"] == 0
          and len(workspaces) == 39, "другой журнал или опись подготовки")
    reasons = {
        "MISSING": "закрепленного доказательства для 28.02 нет",
        "JANUARY": "архивное доказательство относится к другому сигналу",
    }
    refused = []
    for job in attempt["jobs"]:
        model, sid = job["model"], job["slot"]
        slot, handoff, bound = prepare(model)
        check(handoff is not None and slot == calendar[sid,] and sid == f.SLOTS[f.FEB][model]
              and job["snapshot_sha256"] == handoff.previous["snapshot_sha256"], f"{model}: другой вход подготовки")
        workspace_pin(slot, bound, job, commands[sid],
                      [row for row in workspaces if (row["slot"], row["model"]) == (sid, model)])
        for case, reason in reasons.items():
            ref = source[model, f.FEB, case]
            report = dict(model=model, signal=f.FEB, scope=f.PREPARATION, authorization=ref["authorization"],
                          status=ref["evidence"], step=ref["step"], reason=reason)
            result = analyze(slot, bound, report, lock_sha256=job["packet_lock_sha256"], targets_sha256=None)
            refused.append(refusal_row(case, result, status=ref["consumer"], step=ref["step"]))
    return refused


def assemble(root):
    calendar = index(read_table(root / SCHEDULE), "slot")
    check(len(calendar) == 72 and all(row["authorization"] == "NOT_GRANTED" for row in calendar.values()),
          "изменился допуск расписания")
    lines, summaries, additions, refusals = january(root, calendar)
    compare_archive(root, lines, summaries, additions)
    refusals.extend(february(root, calendar))
    return lines, summaries, additions, refusals


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def publish_outputs(root, destination, tables):
    lines, summaries, additions, refusals = tables
    refused_fields = ("case", "model", "signal", "slot", "scope", "authorization", "submission",
                      "status", "step", "reason", "packet_lock_sha256", "security_id")
    for name, records, fields in (
        ("breakdown.csv", lines, tuple(lines[0])),
        ("summary.csv", summaries, tuple(summaries[0])),
        ("additions.csv", additions, tuple(additions[0])),
        ("refusals.csv", refusals, refused_fields),
    ):
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows({
                key: "|".join(value) if isinstance(value, tuple) else value for key, value in row.items()
            } for row in records)
    limits = json.loads((root / R36_OUT / "report.json").read_bytes())["source_limits"]
    write_json(destination / "report.json", dict(
        status="PASS", revision=REVISION, authorization="NOT_GRANTED", new_searches=0, new_trades=0, annual="NOT_RUN",
        january=dict(scope="ARCHIVE_TEST_ONLY", books=len(summaries), targets=len(lines),
                     positive_targets=sum(row["positive_targets"] for row in summaries),
                     nonzero=sum(row["nonzero"] for row in summaries), r36="MATCH",
                     provenance="UNKNOWN", submission="STOP"),
        february=dict(account_through="2020-02-28", scope="PREPARATION_ONLY", refusals=6, workspace_entries=39,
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
        step = "allocation"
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
