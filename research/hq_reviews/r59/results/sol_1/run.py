"""Подготовить три зафиксированные задачи и статически проверить 24 матрицы M"""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r20.results.sol_1 import run as r20
from research.hq_reviews.r59.results.sol_1.adapter import issue_response, packet_targets, process
from research.hq_reviews.r59.results.sol_1.solver.account import (
    INTERPOLATIONS, TARGETS, Refusal, exact_current, matrix_hash, parse_account, require, table,
)
from research.hq_reviews.r59.results.sol_1.solver.certificate import FEE, NAME, RISKY, covariance_pivots, moments
from research.hq_reviews.r59.results.sol_1.solver.scenarios import build
from research.hq_reviews.r59.results.sol_1.solver.wire import csv_bytes, hash_bytes, json_bytes


BASE = "1d7e8fca4d1c0ed89f12509e296e943ff67c216e"
R58 = "research/hq_reviews/r58"
R59 = "research/hq_reviews/r59"
PIN = f"{R59}/kit.sha256"
PIN_HASH = "c8cc6a6221f42f938a44846f5f8c404b6372ae31af18eed5d28e8332f999f9e2"
SCHEDULE = f"{R59}/kit/schedule.json"
FORECAST_INDEX = f"{R59}/inputs/forecasts.csv"
R58_MANIFEST = f"{R58}/inputs/manifest.csv"
LIBRARIES = f"{R58}/inputs/libraries.sha256"
R22 = "research/hq_reviews/r22/results/sol_1"
OLD_TARGETS = "research/hq_reviews/r39/attempt/verified/M.csv"
OLD_PACKET = "research/hq_reviews/r45/results/sol_1/output/packets.csv"
DATES = ("2019-12-31", "2020-02-28", "2020-03-31")
CASE_FILES = tuple(f"{R59}/kit/M_{signal}.json" for signal in DATES)


def hashes_file(path):
    pairs = [(name, digest) for digest, name in (line.split("  ", 1) for line in path.read_text().splitlines())]
    require(len(pairs) == len(dict(pairs)), (path.name,), "повтор файла")
    return dict(pairs)


def check_pins(root, pins):
    for path, digest in pins.items():
        file = root / path
        require(file.is_file(), (path,), "исходный файл отсутствует", "UNKNOWN")
        require(file.resolve() == file and hash_bytes(file.read_bytes()) == digest, (path,), "другая версия входа")


def read_json(root, path):
    return json.loads((root / path).read_bytes())


def pinned_inputs(root):
    check_pins(root, {PIN: PIN_HASH})
    listing = hashes_file(root / PIN)
    needed = (R58_MANIFEST, LIBRARIES, SCHEDULE, FORECAST_INDEX, f"{R59}/CONTRACT.md", *CASE_FILES)
    pins = {name: listing[name] for name in needed}
    check_pins(root, pins)
    slots = read_json(root, SCHEDULE)
    require(len(slots) == 72 and all(r["authorization"] == "NOT_GRANTED" for r in slots),
            ("schedule",), "другой статус годовых слотов")
    nominal_m = [r for r in slots if r["path"] == "nominal" and r["model"] == "M"]
    signals = tuple(r["signal"] for r in nominal_m)
    require(len(signals) == 12 and tuple(sorted(set(signals))) == signals, ("schedule",), "неполный календарь M")
    days = [day for row in nominal_m for day in row["days"]]
    require(len(days) == 252 and days == sorted(set(days)), ("schedule",), "неполная последовательность 252 сессий")
    forecasts = {signal: f"{R58}/results/astra/output/forecasts/{signal}_history/forecast.json" for signal in signals}
    original = table(root / R58_MANIFEST, ("group", "path", "sha256", "blob"))
    manifest = {row["path"]: row["sha256"] for row in original}
    old_material = (OLD_TARGETS, OLD_PACKET, *(f"{R22}/{name}" for name in (
        "proof.py", "run.py", "search.py", "verify.py", "requirements.txt",
    )))
    additional = {**{path: manifest[path] for path in old_material},
                  **{path: listing[path] for path in forecasts.values()},
                  **hashes_file(root / LIBRARIES)}
    check_pins(root, additional)
    return slots, signals, days, forecasts, {PIN: PIN_HASH, **pins, **additional}


def study_covariance(root, signals, forecasts):
    columns = ("model", "signal", "method", "active", "scenarios", "last_exit", "separate", "once")
    expected = {r["signal"]: r for r in table(root / FORECAST_INDEX, columns) if r["model"] == "M"}
    require(set(expected) == set(signals), ("forecast_index",), "другой набор исторических прогнозов")
    rows, evidence = [], {}
    for signal in signals:
        path = forecasts[signal]
        document = read_json(root, path)
        names, matrices = build(document, signal, document["ids"])
        baseline = expected[signal]
        require(baseline["method"] == "history" and baseline["last_exit"] == document["last_train_exit"],
                ("M", signal), "другая версия исторического прогноза")
        for mode in INTERPOLATIONS:
            matrix = matrices[mode]
            binary_hash = matrix_hash(matrix)
            require(binary_hash == baseline[mode], ("M", signal, mode), "другая матрица сценариев")
            cov = moments(matrix, names)[2]
            pivots = covariance_pivots(cov)
            positive = len(pivots) == 16 and min(pivots) > 0
            status = "PROVED" if positive else "UNKNOWN"
            rows.append((signal, mode, binary_hash, len([pivot for pivot in pivots if pivot > 0]), str(min(pivots)), status))
            evidence[f"{signal}/{mode}"] = dict(path=path, matrix_sha256=binary_hash, ids=list(names),
                                               pivots=[str(value) for value in pivots], strict_convexity=status)
    return rows, evidence


def check_old_packet(root, request, input_hashes):
    account = parse_account([request["state"]], request["holdings"], request["quotes"])
    archived = table(root / OLD_TARGETS, TARGETS)
    targets = packet_targets(account, [(r["model"], r["signal"], r["security_id"], r["rule_status"],
                                        int(r["target_shares"])) for r in archived])
    raw = [r20.raw_order((*account.key, sid), (str(account.held[sid]), str(account.marks[sid])),
                         (target["rule"], str(target["shares"]))) for sid, target in targets.items()]
    cash = Fraction(request["state"]["settled_usd"])
    frozen_cols = ("model", "signal", "security_id", "held", "target", "change", "limit_cents", "reserve_usd",
                   "required_exit", "targets_sha256", "submission")
    frozen = [row for row in table(root / OLD_PACKET, frozen_cols, ("account_sha256", "queue_sha256")) if row["model"] == "M"]
    expected = {row["security_id"]: row for row in frozen}
    require(len(expected) == len(frozen) and expected.keys() == targets.keys(), account.key, "отличается состав пакета")
    actual = []
    for model, signal, sid, _, sent, limit in r20.submit_packet(account.key, raw, cash):
        target = targets[sid]
        cents = int(Fraction(limit) * 100) if sent else None
        purchase_reserve_micro = sent * cents * 10_003 if sent > 0 and cents is not None else 0
        required_exit = sid not in account.active
        persisted = expected[sid]
        limit_matches = persisted["limit_cents"] == (str(cents) if cents is not None else "NOT_APPLICABLE")
        require((model, signal) == (persisted["model"], persisted["signal"])
                and account.held[sid] == int(persisted["held"]) and target["shares"] == int(persisted["target"])
                and sent == int(persisted["change"]) and limit_matches
                and purchase_reserve_micro == Fraction(persisted["reserve_usd"]) * 1_000_000
                and required_exit == (persisted["required_exit"] == "YES")
                and persisted["targets_sha256"] == input_hashes[OLD_TARGETS] and persisted["submission"] == "STOP",
                (*account.key, sid), "изменился пакет опубликованных целей")
        actual.append(dict(security_id=sid, held=account.held[sid], shares=target["shares"], rule=target["rule"],
                           change=sent, limit_cents=cents, reserve_micro=purchase_reserve_micro,
                           required_exit=required_exit))
    return dict(model="M", signal=account.signal, control="PUBLISHED_THIRD_TARGETS", status="OK", targets=targets,
                orders=sum(bool(row["change"]) for row in actual), reserve_micro=sum(row["reserve_micro"] for row in actual),
                required_exits=sum(row["required_exit"] for row in actual), rows=actual, submission="STOP")


def job_report(output, root):
    home = output / "jobs"
    home.mkdir()
    result, cases = [], {}
    for path in CASE_FILES:
        req = read_json(root, path)
        day = req["date"]
        account = parse_account([req["state"]], req["holdings"], req["quotes"])
        folder = home / day
        staged = process(req, folder)
        require(staged["status"] == "OK", account.key, str(staged.get("issues")), staged["status"])
        verified = process({**req, "op": "verify"}, folder)
        require(verified["status"] == "UNKNOWN" and verified["issues"][0]["key"].endswith("certificates.json"),
                account.key, "отсутствие результата не остановило проверку")
        current = exact_current(account)
        out = sorted(current.keys() - set(account.active))
        exit_turnover = sum((current[sid] for sid in out), Fraction(0))
        binary_exit = sum((Fraction(float(current[sid])) for sid in out), Fraction(0))
        exit_fee = FEE * exit_turnover
        result.append((day, len(account.active), len(account.held), len(out), "|".join(out),
                       int(account.nav * exit_turnover * 1_000_000), str(exit_turnover), str(binary_exit),
                       int(account.nav * exit_fee * 1_000_000), str(RISKY * exit_fee), str(NAME * exit_fee),
                       staged["status"], verified["status"]))
        cases[day] = dict(input=path, work=f"jobs/{day}", stage=staged, verify_before_search=verified)
    return result, cases


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    if args.root.resolve() != ROOT:
        parser.error("укажите корень репозитория этого расчета")
    output = args.output
    output.mkdir(parents=True, exist_ok=False)
    try:
        slots, signals, days, forecast_paths, pins = pinned_inputs(ROOT)
        covariance, witnesses = study_covariance(ROOT, signals, forecast_paths)
        jobs, commands = job_report(output, ROOT)
        packet = check_old_packet(ROOT, read_json(ROOT, CASE_FILES[1]), pins)
        report = dict(base_revision=BASE, scope="STATIC_ONLY", status="OK", staged_jobs=len(jobs), searches_run=0,
                      signals=len(signals), transitions=len(days),
                      future_search_command="UNVERIFIED_NOT_GRANTED", annual_slots=len(slots),
                      annual_authorization="NOT_GRANTED", new_targets="UNKNOWN", verified_new_jobs=0,
                      strict_transition="STOP", submission="STOP", actual_execution="UNKNOWN",
                      matrices_checked=len(covariance), positive_definite=sum(row[-1] == "PROVED" for row in covariance))
    except Refusal as error:
        (output / "receipt.json").write_bytes(json_bytes({**issue_response(error), "submission": "STOP"}))
        return 2 if error.issue["status"] == "STOP" else 3

    tables = {
        "covariance.csv": (("signal", "interpolation", "matrix_sha256", "positive_pivots", "minimum_pivot",
                            "strict_convexity"), covariance),
        "jobs.csv": (("signal", "active", "positions_in_problem", "mandatory_exits", "exit_ids", "exit_value_micro",
                      "exit_turnover_exact", "exit_turnover_binary64", "exit_fee_micro",
                      "risky_cap_rhs_reduction", "issue_cap_rhs_reduction", "stage", "verify"), jobs),
    }
    for name, (header, rows) in tables.items():
        (output / name).write_bytes(csv_bytes(header, rows))
    docs = {"receipt.json": report, "jobs.json": commands, "covariance_witnesses.json": witnesses,
            "third_packet_control.json": packet, "input_versions.json": dict(revision=BASE, sha256=pins)}
    for name, document in docs.items():
        (output / name).write_bytes(json_bytes(document))
    return 0


if __name__ == "__main__":
    sys.exit(main())
