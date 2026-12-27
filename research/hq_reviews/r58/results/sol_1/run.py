"""Статическая сверка состава и кассовых порогов за 12 сигналов США"""

import argparse
import csv
from fractions import Fraction
import json
from pathlib import Path
import sys
from typing import Any


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r58 import common
from research.hq_reviews.r58.results.sol_1.adapter import (
    CENT_MICRO, FEE_BP, MODELS, Refusal, limit_cents, process, purchase_micro, read_cents, require, signal_inputs,
)


BASE = "a244ab27e77a31bbaf8646dca5916e8eb1e9ed59"
R25 = "research/hq_reviews/r25"
R58 = "research/hq_reviews/r58"
SLOTS = "research/hq_reviews/r29/inputs/slots.csv"
MANIFEST = f"{R58}/inputs/manifest.csv"
HANDOFF = f"{R58}/inputs/handoff.sha256"
HANDOFF_SHA = "8b7db1fe8b33b1a4351e5ee70daf10dd315189bd78703338ccb98dc2c10e3834"
LIBRARIES = f"{R58}/inputs/libraries.sha256"
BOUNDARIES = f"{R58}/inputs/annual/windows.csv"
UNIVERSE = f"{R25}/inputs/universe.csv"
MARKS = f"{R25}/results/sol_1/output/marks.csv"
EVENTS = f"{R25}/results/terra_b/final/events.csv"
FIRST, SECOND, MARCH, MISSING_DAY = "2019-12-31", "2020-01-31", "2020-03-31", "2020-11-30"
PFE = "CUSIP.717081103"


def hash_list(path):
    pairs = [(name, digest) for digest, name in (line.split("  ", 1) for line in path.read_text().splitlines())]
    require(len(dict(pairs)) == len(pairs), path.name, "повтор файла в описи")
    return dict(pairs)


def verify_paths(root, hashes):
    for path, digest in hashes.items():
        file = root / path
        require(file.is_file(), path, "нет закрепленного файла", "UNKNOWN")
        require(file.resolve() == file and common.digest(file) == digest, path, "отличается закрепленный SHA-256")


def control_path(model, table):
    return f"{R25}/pilot/nominal/{model}/{table}.csv"


def account_path(model):
    return f"{R58}/inputs/annual/{model}.json"


def input_versions(root):
    verify_paths(root, {HANDOFF: HANDOFF_SHA, MANIFEST: common.MANIFEST})
    handoff = hash_list(root / HANDOFF)
    shared = {path: handoff[path] for path in (LIBRARIES, BOUNDARIES, f"{R58}/common.py", f"{R58}/ADMISSION.json",
                                              f"{R58}/CONTRACT.md", f"{R58}/PROTOCOL.md",
                                              *(account_path(model) for model in MODELS))}
    verify_paths(root, shared)
    libraries = hash_list(root / LIBRARIES)
    rows = common.read(root / MANIFEST)
    manifests = {row["path"]: row["sha256"] for row in rows}
    controls = {path: manifests[path] for path in (EVENTS, *(control_path(model, table) for model in MODELS
                                                            for table in ("daily", "signals", "submitted")))}
    verify_paths(root, {**libraries, **controls})
    common.pins("calendar", "marks")
    verified = {row["path"]: row["sha256"] for row in rows if row["group"] in ("calendar", "marks")}
    return {HANDOFF: HANDOFF_SHA, MANIFEST: common.MANIFEST, **shared, **libraries, **controls, **verified}


def flat_account(model, signal) -> dict[str, Any]:
    return dict(model=model, date=signal, cash_micro=100_000_000_000, unsettled=[], rights=[],
                stock={}, marks_cents={}, nav_micro=100_000_000_000)


def records_by_signal(rows, signals, key):
    grouped = {signal: [] for signal in signals}
    for row in rows:
        require(row["signal"] in grouped, key, "лишняя дата сигнала")
        grouped[row["signal"]].append(row)
    return grouped


def request_for(model, signal, account, universe, marks, operation="prepare") -> dict[str, Any]:
    return dict(op=operation, model=model, date=signal, account=account, universe=universe[signal], marks=marks[signal])


def annual_tables(grid, boundaries, universe, marks):
    admission, thresholds = [], []
    require(tuple(boundaries) == tuple(grid), BOUNDARIES, "сигнальные даты отличаются от сетки")
    for signal, (sessions, keys) in grid.items():
        market = signal_inputs(signal, universe[signal], marks[signal])
        rows = {r["security_id"]: r for r in marks[signal]}
        bound = boundaries[signal]
        require(market.known == set(keys) and market.marks.keys() == set(keys)
                and (bound["execution"], bound["end"], int(bound["sessions"]), int(bound["known"]), int(bound["active"]))
                == (sessions[0], sessions[-1], len(sessions), len(keys), len(market.active))
                and all(mark.next_session == sessions[0] for mark in market.marks.values()),
                signal, "состав сигнальных строк расходится с границами штаба")
        total, missing_active, missing_inactive = 0, 0, []
        for sid in keys:
            mark = market.marks[sid]
            row = rows[sid]
            active = sid in market.active
            known = mark.cents is not None
            limit = limit_cents(mark.cents, 1) if active and mark.cents is not None else None
            reserve = purchase_micro(limit) if limit is not None else None
            if reserve is not None:
                total += reserve
            if not known:
                if active:
                    missing_active += 1
                else:
                    missing_inactive.append(sid)
            admission.append(dict(
                signal=signal, security_id=sid, symbol=row["source_symbol"], active=int(active), ordinal=row["ordinal"],
                observed_cents=mark.cents, one_lot_limit_cents=limit, one_lot_reserve_micro=reserve,
                flat_status=("OK" if known else "UNKNOWN") if active else ("NOT_REQUIRED" if known else "DIAGNOSTIC_UNKNOWN"),
                held_status="OK" if known else "UNKNOWN", exit_if_held=int(not active), reason=mark.reason,
            ))
        require(int(bound["mark_gaps"]) == missing_active + len(missing_inactive), signal, "иное число пропусков отметок")
        req = request_for("M", signal, flat_account("M", signal), universe, marks)
        flat = process(req)
        thresholds.append(dict(signal=signal, next_session=sessions[0], active=len(market.active), known=len(keys),
                               possible_exit_issues=len(keys) - len(market.active), active_mark_gaps=missing_active,
                               optional_mark_gaps=len(missing_inactive), conditional_block_keys=" ".join(missing_inactive),
                               flat_prepare=flat["status"], one_lot_reserve_micro=total if not missing_active else None))
    return admission, thresholds


def march_inputs(root, universe, marks, threshold):
    inputs, totals, exits, example = {}, [], [], None
    for model in MODELS:
        account = json.loads((root / account_path(model)).read_bytes())
        request = request_for(model, MARCH, account, universe, marks)
        result = process(request)
        require(result["status"] == "OK", f"{model}/{MARCH}", str(result.get("issues")), result["status"])
        inputs[model] = result
        if model == "M":
            example = {"request": request, "response": result}
        gone = [row for row in result["quotes"] if row["active"] == "0"]
        shares, exit_value = 0, 0
        for row in gone:
            sid = row["security_id"]
            n, cents = account["stock"][sid], account["marks_cents"][sid]
            value = n * cents * CENT_MICRO
            exits.append(dict(model=model, signal=MARCH, security_id=sid, held=n,
                              mark_cents=cents, sell_limit_cents=limit_cents(cents, -n), market_value_micro=value))
            shares += n
            exit_value += value
        cash = account["cash_micro"]
        totals.append(dict(model=model, signal=MARCH, nav_micro=account["nav_micro"], mandatory_exits=len(gone),
                           exit_shares=shares, exit_market_value_micro=exit_value, available_purchase_micro=cash,
                           one_lot_reserve_micro=threshold, remaining_after_one_lot_micro=cash - threshold))
    return inputs, totals, exits, example


def integer_units(text, units, key):
    value = Fraction(text) * units
    require(value.denominator == 1 and value >= 0, key, "сумма не лежит на заданной денежной сетке")
    return value.numerator


def control_account(model, signal, daily, frozen, events):
    key = f"{model}/{signal}/control"
    stock, marks = {}, {}
    for sid, row in frozen.items():
        quantity = int(row["held_shares"])
        if quantity:
            stock[sid] = quantity
            marks[sid] = read_cents(row["mark_usd"], f"{key}/{sid}")
    rights = []
    if signal == SECOND:
        for event in events:
            sid, origin, planned = event["security_id"], event["date"], event["scheduled_date"]
            if planned > signal:
                require(event["event_type"] == "dividends" and event["usability"] == "CONDITIONAL"
                        and event["source_status"] == "cash_amount_and_payable_supported"
                        and event["basis_failure"] == event["cash_failure"] == "False",
                        key, "другое условие прежнего права")
                rate = integer_units(event["cash_per_share_usd"], 1_000_000, key)
                rights.append(dict(security_id=sid, origin=origin, planned=planned, amount_micro=stock.get(sid, 0) * rate))
    rights.sort(key=lambda r: (r["security_id"], r["origin"]))

    def get_money(part):
        return integer_units(daily[f"archive_{part}_usd"], 1_000_000, key)

    require(get_money("unsettled") == 0 and get_money("rights") == sum(r["amount_micro"] for r in rights)
            and get_money("equity") == sum(stock[sid] * marks[sid] * CENT_MICRO for sid in stock), key,
            "компоненты прежнего счета расходятся")
    return dict(model=model, date=signal, cash_micro=get_money("settled"), unsettled=[], rights=rights,
                stock=stock, marks_cents=marks, nav_micro=get_money("nav"))


def check_controls(root, universe, marks):
    # Только уже возникшие права первого удержания и известные на тот день плановые сроки
    events = []
    with (root / EVENTS).open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["signal"] != FIRST:
                break
            require(row["date"] <= SECOND, EVENTS, "первое окно содержит более позднее право")
            events.append(row)
    controls = []
    for model in MODELS:
        days = {r["date"]: r for r in common.read(root / control_path(model, "daily")) if r["date"] in (FIRST, SECOND)}
        targets = records_by_signal(common.read(root / control_path(model, "signals")), (FIRST, SECOND), "control targets")
        submitted = records_by_signal(common.read(root / control_path(model, "submitted")), (FIRST, SECOND), "control orders")
        for signal in (FIRST, SECOND):
            key = f"{model}/{signal}/control"
            frozen = {r["security_id"]: r for r in targets[signal]}
            require(len(frozen) == len(targets[signal]) and days[signal]["book"] == model
                    and all(row["model"] == model for row in frozen.values()), key, "повтор или чужая книга в контроле")
            account = control_account(model, signal, days[signal], frozen, events)
            request = request_for(model, signal, account, universe, marks)
            prepared = process(request)
            require(prepared["status"] == "OK", key, str(prepared.get("issues")), prepared["status"])
            require({r["security_id"]: (int(r["held_shares"]), read_cents(r["mark_usd"], key)) for r in prepared["holdings"]}
                    == {sid: (int(r["held_shares"]), read_cents(r["mark_usd"], key)) for sid, r in frozen.items()},
                    key, "подготовленные количества и отметки отличаются от сохраненных")
            request.update(op="packet", targets={sid: dict(shares=int(r["target"]), rule=r["rule"])
                                                  for sid, r in frozen.items()})
            result = process(request)
            require(result["status"] == "OK", key, str(result.get("issues")), result["status"])
            active = {r["security_id"] for r in universe[signal] if r["active"] == "1"}
            expected = sorted(
                (dict(security_id=r["security_id"], held=int(r["held_at_signal"]), change=int(r["signed_order"]),
                      limit_cents=read_cents(r["order_limit_usd"], key), required_exit=r["security_id"] not in active)
                 for r in submitted[signal]), key=lambda r: r["security_id"],
            )
            require(result["orders"] == expected, key, "подачи отличаются от сохраненного пакета")
            expected_reserve = sum(r["change"] * r["limit_cents"] * (10_000 + FEE_BP) for r in expected if r["change"] > 0)
            require(result["reserve_micro"] == expected_reserve, key, "резерв отличается от сохраненных подач")
            controls.append(dict(model=model, signal=signal, status="OK", targets=len(frozen), orders=len(expected),
                                 reserve_micro=expected_reserve, available_cash_micro=account["cash_micro"]))
    return controls


def missing_mark_control(universe, marks):
    account = flat_account("M", MISSING_DAY)
    request = request_for("M", MISSING_DAY, account, universe, marks)
    with_zero = process(request)
    # Условная отметка счета нужна только для согласования искусственного NAV
    held = {**account, "stock": {PFE: 1}, "marks_cents": {PFE: 1}, "nav_micro": account["nav_micro"] + CENT_MICRO}
    with_one = process({**request, "account": held})
    key = f"M/{MISSING_DAY}/{PFE}"
    require(with_zero["status"] == "OK" and [r["key"] for r in with_zero["diagnostics"]] == [key]
            and with_one["status"] == "UNKNOWN" and [r["key"] for r in with_one["issues"]] == [key],
            key, "различие нулевого и ненулевого остатка потеряно")
    return dict(scope="SYNTHETIC_ACCOUNTS_AT_PINNED_SIGNAL", security_id=PFE, signal=MISSING_DAY,
                zero=dict(status=with_zero["status"], diagnostics=with_zero["diagnostics"]),
                positive=with_one)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def calculate(root):
    hashes = input_versions(root)
    grid = common.calendar()
    boundaries = {key[0]: row for key, row in common.index(common.read(root / BOUNDARIES), "signal").items()}
    universe = records_by_signal(common.read(root / UNIVERSE), grid, "universe")
    marks = records_by_signal(common.read(root / MARKS), grid, "marks")
    admission, thresholds = annual_tables(grid, boundaries, universe, marks)
    threshold = next(row["one_lot_reserve_micro"] for row in thresholds if row["signal"] == MARCH)
    require(threshold is not None, MARCH, "нет общего порога для активных выпусков", "UNKNOWN")
    prepared, balances, exits, example = march_inputs(root, universe, marks, threshold)
    controls = check_controls(root, universe, marks)
    pfe = missing_mark_control(universe, marks)
    slots = common.read(root / SLOTS)
    approval = json.loads((root / R58 / "ADMISSION.json").read_bytes())
    require(len(slots) == 72 and all(r["authorization"] == "NOT_GRANTED" for r in slots)
            and approval["annual_calls"] == 0 and approval["annual_scope"] == "STATIC_ADAPTERS_ONLY"
            and approval["strict"] == "STOP", "authorization", "другой допуск годовой сборки")
    counts = dict(signals=len(grid), marks=len(admission), admitted_marks=sum(row["observed_cents"] is not None for row in admission),
                  transitions=sum(len(sessions) for sessions, _ in grid.values()), control_orders=sum(r["orders"] for r in controls),
                  prepared_march=len(prepared))
    receipt = dict(status="OK", base_revision=BASE, scope="STATIC_ADAPTERS_ONLY", mode="PLAN_CLOSE", **counts,
                   annual_slots=72, annual_authorization="NOT_GRANTED", new_decisions=0, new_trades=0,
                   strict_transition_2020_03_02="STOP", S09_M2="STOP", submission="STOP", real_execution="UNKNOWN",
                   actual_credit="UNKNOWN", actual_spendable_cash="UNKNOWN", year_end_nav="UNKNOWN",
                   first_signal_mark_gap=dict(status="UNKNOWN", key=f"{MISSING_DAY}/{PFE}", condition="POSITIVE_HOLDING"))
    tables = {"admission.csv": admission, "annual_thresholds.csv": thresholds, "march_accounts.csv": balances,
              "march_exits.csv": exits, "short_control.csv": controls}
    documents = {"example.json": example, "receipt.json": receipt, "pfe_condition.json": pfe,
                 "input_versions.json": dict(revision=BASE, python="CPython 3.13", dependencies="stdlib", sha256=hashes)}
    return prepared, tables, documents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.root.resolve() != ROOT:
        parser.error("укажите корень репозитория этого адаптера")
    args.output.mkdir(parents=True, exist_ok=False)
    try:
        prepared, tables, documents = calculate(ROOT)
    except Refusal as error:
        write_json(args.output / "receipt.json", dict(status=error.status, issues=[error.issue], submission="STOP"))
        return 1
    except common.Stop as error:
        write_json(args.output / "receipt.json", dict(status="STOP", issues=[{"key": "inputs", "reason": str(error)}],
                                                       submission="STOP"))
        return 1
    for name, rows in tables.items():
        write_table(args.output / name, rows)
    for name, value in documents.items():
        write_json(args.output / name, value)
    for model, result in prepared.items():
        path = args.output / "prepare" / model
        path.mkdir(parents=True)
        write_table(path / "state.csv", [result["state"]])
        write_table(path / "holdings.csv", result["holdings"])
        write_table(path / "marks.csv", result["quotes"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
