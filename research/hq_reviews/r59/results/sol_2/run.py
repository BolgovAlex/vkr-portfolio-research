from argparse import ArgumentParser
from collections import defaultdict
import csv
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import Failure, MODELS, PATHS, decision_windows, require, walk
from journal import Journal, compare_paths, read_journal, read_json, write_csv, write_json
from synthetic import B, NEW, PAYMENT, RELEASE, SALE, SECOND, T2, Fixture, slots


BASE = "1d7e8fca4d1c0ed89f12509e296e943ff67c216e"
R25 = "research/hq_reviews/r25"
R59 = "research/hq_reviews/r59"
SCHEDULE = f"{R59}/kit/schedule.json"
SESSIONS = f"{R25}/inputs/sessions.csv"
WINDOWS = f"{R25}/inputs/windows.csv"
PINS = (SCHEDULE, SESSIONS, WINDOWS)
REAL_STATUS = {"source_revision": BASE, "annual_slots": {"used": 0, "total": 72, "authorization": "NOT_GRANTED"},
               "annual_outcomes": "UNKNOWN", "annual_risk": "UNKNOWN", "actual_cash_available": "UNKNOWN",
               "market_execution": "UNKNOWN", "event_completeness": "UNKNOWN",
               "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP"}


def check_pins(repo):
    hashes = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, name = line.split()
        require(name not in hashes, name, "Повтор хеша")
        hashes[name] = digest
    require(hashes.keys() == set(PINS), "inputs.sha256", "Не совпадает опись входов роли")
    for name in PINS:
        path = repo / name
        require(path.is_file(), name, "Закрепленный вход отсутствует", "UNKNOWN")
        require(sha256(path.read_bytes()).hexdigest() == hashes[name], name, "Изменился хеш закрепленного входа")


def rows(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def static_schedule(repo):
    check_pins(repo)
    schedule = read_json(repo / SCHEDULE)
    windows = rows(repo / WINDOWS)
    by_signal = defaultdict(list)
    session_rows = rows(repo / SESSIONS)
    for s in session_rows:
        by_signal[s["signal"]].append(s["date"])
    require(len(schedule) == 72 and len(windows) == 12 and len(session_rows) == 252
            and len({r["date"] for r in session_rows}) == 252
            and list(by_signal) == [w["signal"] for w in windows]
            and [r["date"] for r in session_rows] == sorted(r["date"] for r in session_rows),
            SCHEDULE, "Размер или порядок закрепленного календаря расходится")
    require([row["slot"] for row in schedule] == list(range(1, 73))
            and [row["path"] for row in schedule] == [path for path in PATHS for _ in range(36)],
            SCHEDULE, "Номер или проход слота расходится")
    first, summary = [], []
    for path in PATHS:
        groups = decision_windows(path, [row for row in schedule if row["path"] == path])
        first.extend(f"{path}/{m}/2019-12-31/decision" for m in MODELS)
        require(groups[0][0] == "2019-12-31" and groups[-1][1][-1] == "2020-12-30",
                path, "Границы годового горизонта расходятся")
        for (signal, days, group), source in zip(groups, windows, strict=True):
            require(signal == source["signal"] and days == by_signal[signal] and days[0] == source["execution"]
                    and days[-1] == source["end"] and len(days) == int(source["sessions"]),
                    signal, "Слот расходится с датированными сессиями R25")
            for slot in group:
                require(slot["authorization"] == "NOT_GRANTED", str(slot["slot"]), "Нарушена граница допуска")
                summary.append({"path": path, "slot": slot["slot"], "model": slot["model"], "signal": signal,
                                "first_session": days[0], "last_session": days[-1], "sessions": len(days),
                                "authorization": slot["authorization"]})
    return summary, first


def replay_synthetic(out):
    for path in PATHS:
        journal = Journal(out / path, path)
        fixture = Fixture(path)
        result = walk(path, slots(path), fixture, journal)
        require(result["status"] == "OK", path, f"Искусственный пример: {result.get('issues')}")
        journal.finish(result)
    comparison = compare_paths(out / "nominal", out / "zero")
    require(comparison["status"] == "OK" and comparison["equal"] and comparison["files_compared"] == 12,
            "synthetic/compare", f"Расходятся искусственные проходы: {comparison.get('first_difference')}")
    write_json(out / "comparison.json", comparison)
    with TemporaryDirectory(dir=out) as temp:
        changed = Path(temp) / "zero"
        journal = Journal(changed, "zero")
        journal.finish(walk("zero", slots("zero"), Fixture("zero", "different_right"), journal))
        probe = compare_paths(out / "nominal", changed)
        first = probe.get("first_difference")
        require(first and (first["table"], first["date"]) == ("rights", SECOND),
                "synthetic/compare/rights", "Не найдена первая разница срока права")
        write_json(out / "comparison_changed_right.json", probe)

    stops = {}
    cases = {"second_package_stop": "STOP", "mid_day_unknown": "UNKNOWN", "early_sale_reserve": "STOP",
             "early_sale_credit": "STOP", "mandatory_exit": "STOP"}
    for case, expected in cases.items():
        fixture = Fixture("nominal", case)
        trail = []
        result = walk("nominal", slots("nominal"), fixture, trail.append)
        require(result["status"] == expected, case, f"Получен {result['status']} вместо {expected}")
        stops[case] = {"result": result, "calls": fixture.calls, "journal": trail}
    write_json(out / "stops.json", stops)

    log = list(read_journal(out / "nominal/journal.jsonl"))
    selected = {(e["kind"], e["model"], e["date"]): e for e in log}
    packet = selected["decision", "H", SECOND]
    sale = selected["session", "H", SALE]["response"]["advance"]["account"]
    h_cash = {d: selected["session", "H", d]["response"]["advance"]["account"]["cash_micro"]
              for d in (SALE, PAYMENT, T2, RELEASE)}
    bad_reserve = stops["early_sale_reserve"]["journal"][-1]["response"]
    good_order = next(r for r in packet["packet"]["orders"] if r["security_id"] == NEW)
    bad_order = next(r for r in bad_reserve["orders"] if r["security_id"] == NEW)
    refusal = selected["session", "B", SALE]["response"]["market"]["fills"][0]
    require(refusal["security_id"] == B and refusal["filled"] == 0 and good_order["change"] == 197
            and bad_order["change"] == 921 and sale["unsettled"][0]["amount_micro"] == 75_977_200_000,
            "synthetic/liquidity", "Расходятся контрольные количества или выручка")
    example = {"scope": "SYNTHETIC_ONLY", "signal": SECOND, "sale": SALE, "payment": PAYMENT, "settlement_t2": T2,
               "release": RELEASE, "cash_at_signal_micro": packet["request"]["account"]["cash_micro"],
               "correct_buy_shares": good_order["change"], "early_credit_buy_shares": bad_order["change"],
               "correct_reserve_micro": packet["packet"]["reserve_micro"],
               "early_credit_reserve_micro": bad_reserve["reserve_micro"],
               "net_sale_micro": sale["unsettled"][0]["amount_micro"], "H_cash_on_closes_micro": h_cash,
               "payment_after_exit_micro": selected["session", "H", PAYMENT]["response"]["advance"]["paid_micro"],
               "B_refusal": refusal, "M_empty_packet": selected["decision", "M", SECOND]["packet"],
               "second_package_stop": stops["second_package_stop"]["result"]["last_common"],
               "mid_day_unknown": stops["mid_day_unknown"]["result"]["last_common"]}
    write_json(out / "example.json", example)
    return example


def summarize(out):
    hashes = [(f.relative_to(out).as_posix(), sha256(f.read_bytes()).hexdigest())
              for f in sorted(out.rglob("*")) if f.is_file()]
    (out / "output.sha256").write_text("".join(f"{h}  {name}\n" for name,h in hashes), encoding="utf-8", newline="\n")


def run(repo, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        schedule, first = static_schedule(repo)
        write_csv(out / "schedule_check.csv", tuple(schedule[0]), schedule)
        example = replay_synthetic(out / "synthetic")
        write_json(out / "status.json", {**REAL_STATUS, "status": "OK", "first_blockers": first,
                   "schedule_slots_checked": len(schedule), "sessions_per_book_and_path": 252,
                   "synthetic_last_close": read_json(out / "synthetic/nominal/status.json")["last_common"],
                   "synthetic_cash_case": {"correct_shares": example["correct_buy_shares"],
                                           "with_early_credit": example["early_credit_buy_shares"]}})
    except (Failure, OSError, KeyError, ValueError) as error:
        status = error.status if isinstance(error, Failure) else "UNKNOWN" if isinstance(error, OSError) else "STOP"
        issues = error.issues if isinstance(error, Failure) else [{"key": "r59/sol_2", "reason": str(error)}]
        write_json(out / "status.json", {**REAL_STATUS, "status": status, "issues": issues})
        summarize(out)
        return 2
    summarize(out)
    return 0


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.repo.resolve(), args.out.resolve()))
