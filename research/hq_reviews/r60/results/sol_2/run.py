from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import adapter
from synthetic_test import (
    END, SALE, SECOND, SCOPE, FixtureData, FixtureSolver, opening_request, publication_copy, simulate,
)


BASE = "420c1d52d0cd59f5416fecd43e2ba38f07df8ae9"
R59 = "research/hq_reviews/r59"
REAL_STATUS = {"source_revision": BASE, "annual_slots": {"used": 0, "total": 72, "authorization": "NOT_GRANTED"},
               "solver_invocations": 0, "annual_outcomes": "UNKNOWN", "annual_risk": "UNKNOWN",
               "actual_cash_available": "UNKNOWN", "market_execution": "UNKNOWN", "event_completeness": "UNKNOWN",
               "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP"}
PROBES = {
    "wrong_path": ("STOP", "/receipt/path"), "wrong_date": ("STOP", "/receipt/date"),
    "wrong_cwd": ("STOP", "/receipt/cwd"), "changed_task": ("STOP", "/manifest/plan.json"),
    "missing_task": ("STOP", "/manifest/synthetic_request.json"),
    "missing_proof": ("UNKNOWN", "/verify/representations"),
    "refused": ("STOP", "SYNTHETIC/receipt/budget"),
}


def write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(value, out, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        out.write("\n")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def pins(repo):
    files = {}
    for row in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        pin, name = row.split()
        adapter.require(name not in files, name, "Повтор хеша входа")
        files[name] = pin
    adapter.check_files(repo, files, "inputs.sha256")


class KitInput:
    path = "nominal"

    def __init__(self, path, account):
        self.stage = read_json(path)
        self.account = account
        self.preparations = 0

    def inputs(self, account):
        assert account == self.account
        self.preparations += 1
        return self.stage

    def portfolio(self, account, targets):
        raise AssertionError("Годовой пакет закрыт")


def known_gates(repo, jobs, bridge):
    rows = []
    schedule = read_json(repo / R59 / "kit/schedule.json")
    adapter.require(len(schedule) == 72 and all(r["authorization"] == "NOT_GRANTED" for r in schedule),
                    "schedule.json", "Нет описи 72 закрытых слотов")
    for slot in schedule[:3]:
        model, day = slot["model"], slot["signal"]
        adapter.require(slot["path"] == "nominal" and day == "2019-12-31", "schedule.json", "Иной начальный сигнал")
        relative = f"{R59}/kit/{model}_{day}.json"
        account = bridge.kit.start(model)
        data = KitInput(repo / relative, account)
        request = {"op": "decision", "path": "nominal", "slot": slot["slot"], "model": model, "date": day,
                   "account": account}
        log = []
        result = adapter.process(request, data, jobs / model, None, log.append)
        adapter.require(result["status"] == "STOP" and result["issues"][0]["key"].endswith("/execute")
                        and [r["kind"] for r in log] == ["decision_ticket", "decision_stop"] and data.preparations == 1,
                        relative, "Билет не дошел до границы допуска")
        rows.append({"control": "PINNED_STAGE_ONLY", "source": relative, "request": request,
                     "ticket": log[0]["ticket"], "result": result})
    adapter.require([r["request"]["model"] for r in rows] == list(adapter.MODELS)
                    and [r["request"]["slot"] for r in rows] == [1, 2, 3], "schedule.json", "Иной порядок книг")
    return publication_copy(rows, jobs)


def exercise_refusals(work):
    results = {}
    for name, (status, suffix) in PROBES.items():
        log = []
        mock = FixtureSolver(name, log)
        data = FixtureData("nominal")
        with patch.object(adapter, "bridge_module", lambda: mock):
            result = adapter.process(opening_request(), data, work / name, mock.execute, log.append)
        expected = suffix if not suffix.startswith("/") else "nominal/H/2032-02-02" + suffix
        adapter.require(result["status"] == status and result["issues"][0]["key"] == expected
                        and not data.packet_accounts, "synthetic/" + name, "Отказ не остановил подачу")
        results[name] = {"result": result, "calls": mock.calls, "journal": log}
    mock, log = FixtureSolver(), []
    data = FixtureData("nominal")
    dest = work / "reused"
    with patch.object(adapter, "bridge_module", lambda: mock):
        adapter.process(opening_request(), data, dest, None, log.append)
        result = adapter.process(opening_request(), data, dest, mock.execute, log.append)
    adapter.require(result["status"] == "STOP" and result["issues"][0]["key"].endswith("/work")
                    and len(data.input_accounts) == 1 and not mock.execute_calls,
                    "synthetic/reused", "Каталог удалось использовать повторно")
    results["reused"] = {"result": result, "calls": mock.calls, "journal": log}
    return publication_copy(results, work)


def cash_example(log, partial):
    own = {(row["kind"], row["date"]): row for row in log if row["model"] == "H"}
    account = own["decision_ticket", SECOND]["request"]["account"]
    packet = own["decision_packet", SECOND]["packet"]
    n = account["stock"]["SYN.A"]
    nav = account["nav_micro"]
    mark_micro = packet["marks_cents"]["SYN.A"] * 10_000
    target = packet["targets"]["SYN.A"]["shares"]
    archived_weight_target = nav // (5 * mark_micro)
    close = own["session", SALE]["response"]["advance"]
    sale = own["session", SALE]["response"]["market"]["fills"][0]
    reserve_saved = packet["reserve_micro"]
    extra_shares = archived_weight_target - target
    extra_before_fee = extra_shares * sale["price_cents"] * 10_000
    extra_fee = extra_shares * sale["price_cents"] * 3
    adapter.require((n, nav, archived_weight_target, target, -sale["filled"], reserve_saved)
                    == (200, 104_994_000_000, 167, 134, 66, 0), "synthetic/cash", "Разошелся денежный контроль")
    adapter.require(partial["partial_accounts"]["H"] == close["account"],
                    "synthetic/partial", "Известное частичное закрытие расходится")
    return {"scope": SCOPE, "model": "H", "signal": SECOND, "next_session": SALE, "shares_before": n,
            "nav_at_signal_micro": nav, "cash_at_signal_micro": account["cash_micro"],
            "mark_at_signal_cents": mark_micro // 10_000, "prior_target_weight": "1/5", "own_target_weight": "4/25",
            "shares_with_archived_weight": archived_weight_target, "shares_with_own_weight": target,
            "sell_shares_with_archived_weight": n - archived_weight_target, "sell_shares_with_own_weight": -sale["filled"],
            "execution_cents": sale["price_cents"], "extra_gross_sale_micro": extra_before_fee, "extra_fee_micro": extra_fee,
            "extra_pending_micro": extra_before_fee - extra_fee, "own_buy_reserve_micro": reserve_saved,
            "partial_last_common": partial["last_common"], "partial_H_nav_micro": close["account"]["nav_micro"],
            "partial_H_pending_micro": close["account"]["unsettled"][0]["amount_micro"],
            "partial_B_NAV": "UNKNOWN", "partial_M_NAV": "UNKNOWN", "partial_common_NAV": "UNKNOWN"}


def replay(repo, out):
    bridge = adapter.bridge_module()
    walk, advance = bridge.load("sol_2").walk, bridge.u.load("sol_2")
    with TemporaryDirectory() as temp:
        work = Path(temp).resolve()
        gates = known_gates(repo, work, bridge)
        write_json(out / "known_tickets.json", gates)
        completed = {}
        for path in adapter.PATHS:
            result, log, data, solver = simulate(work / path, path, walk, advance)
            adapter.require(result["status"] == "OK" and result["last_common"] == END and len(data.input_accounts) == 6
                            and data.input_accounts == data.packet_accounts and len(solver.execute_calls) == 6,
                            "synthetic/" + path, "Не завершены шесть искусственных задач")
            completed[path] = result, log
            write_json(out / f"synthetic_{path}.json", publication_copy({"result": result, "journal": log}, work))
        adapter.require(completed["nominal"][0]["accounts"] == completed["zero"][0]["accounts"],
                        "synthetic/paths", "Собственные проходы разошлись")

        stops = {}
        for fault, status in (("second_decision_stop", "STOP"), ("mid_day", "UNKNOWN")):
            result, log, data, _ = simulate(work / fault, "nominal", walk, advance, fault=fault)
            adapter.require(result["status"] == status and result["last_common"] == SECOND,
                            fault, "Неверная граница общего закрытия")
            stops[fault] = {"result": result, "journal": log, "session_calls": data.session_calls}
        write_json(out / "synthetic_stops.json", publication_copy(stops, work))
        example = cash_example(completed["nominal"][1], stops["mid_day"]["result"])
        write_json(out / "cash_example.json", example)
        write_json(out / "refusals.json", exercise_refusals(work))
    return gates


def run(repo, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        pins(repo)
        gates = replay(repo, out)
        report = {"status": "OK", "known_staged": len(gates), "real_execute": "STOP",
                  "first_blockers": [r["result"]["issues"][0]["key"] for r in gates],
                  "synthetic_paths": 2, "synthetic_days_per_path": 4,
                  "synthetic_slots_per_path": 6, "synthetic_refusals": len(PROBES) + 1}
        code = 0
    except (adapter.Failure, KeyError, ValueError, OSError) as error:
        if isinstance(error, adapter.Failure):
            report = {"status": error.status, "issues": error.issues}
        else:
            report = {"status": "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP",
                      "issues": [{"key": "r60/sol_2", "reason": str(error)}]}
        code = 2
    write_json(out / "status.json", {**REAL_STATUS, **report})
    pins_out = [f"{sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(out.iterdir())]
    (out / "output.sha256").write_text("".join(pins_out), encoding="utf-8", newline="\n")
    return code


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.repo.resolve(), args.out.resolve()))
