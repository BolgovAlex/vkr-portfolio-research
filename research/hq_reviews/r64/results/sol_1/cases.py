"""Искусственные запросы только из датированных снимков practice"""

from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any


PRACTICE = Path(__file__).resolve().parents[2] / "practice.py"
START_MICRO = 100_000_000_000
CENT_MICRO = 10_000


def example():
    spec = spec_from_file_location("r64_practice_inputs", PRACTICE)
    if spec is None or spec.loader is None:
        raise ImportError("нет загрузчика закрепленного искусственного примера")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Example()


def active_ids(payload) -> list[str]:
    return [row["security_id"] for row in sorted(payload["universe"], key=lambda row: int(row["ordinal"] or 0))
            if row["active"] == "1"]


def decision_input(model, signal, payload, account=None) -> dict[str, Any]:
    account = account if account is not None else dict(
        model=model, date=signal, stock={}, marks_cents={}, rights=[], unsettled=[],
        nav_micro=START_MICRO, cash_micro=START_MICRO,
    )
    return dict(op="decision", model=model, signal=signal, account=account, **deepcopy(payload))


def signal_inputs(profile):
    return {signal: profile.at_signal(signal) for signal in profile.signals}


def examples(snapshots):
    start, rollover, planned = list(snapshots)[:3]
    previous, payload = snapshots[start], snapshots[rollover]
    old = active_ids(previous)
    new = active_ids(payload)
    retired = next(sid for sid in old if sid not in new)
    entered = next(sid for sid in new if sid not in old)

    marks = payload["marks_cents"]
    stock = {sid: 5_000_000_000 // (marks[sid] * CENT_MICRO) for sid in old}
    own_marks = {sid: marks[sid] for sid in stock}
    equity = sum(stock[sid] * own_marks[sid] * CENT_MICRO for sid in stock)
    free_cash = START_MICRO - equity
    account = dict(model="E", date=rollover, cash_micro=free_cash, nav_micro=START_MICRO,
                   stock=stock, marks_cents=own_marks, rights=[], unsettled=[])

    retained_payload = dict(universe=[{**row, "signal": rollover} for row in previous["universe"]], marks_cents=marks)
    retained = decision_input("E", rollover, retained_payload, deepcopy(account))
    rotated = decision_input("E", rollover, payload, deepcopy(account))
    limited = deepcopy(rotated)
    restricted = limited["account"]
    cash, right = 700_000_000, 2_000_000_000
    restricted["unsettled"] = [dict(security_id=retired, origin=start, release=None,
                                    amount_micro=free_cash - cash - right)]
    restricted["rights"] = [dict(security_id=old[0], origin=start, planned=planned, amount_micro=right)]
    restricted["cash_micro"] = cash

    stale_universe = deepcopy(rotated)
    stale_universe["universe"][0]["signal"] = start
    stale_account = deepcopy(rotated)
    stale_account["account"]["date"] = start
    stale_quote = deepcopy(rotated)
    stale_quote["marks_cents"][retired] = previous["marks_cents"][retired]
    missing_held = deepcopy(rotated)
    del missing_held["marks_cents"][retired]
    missing_active = deepcopy(rotated)
    del missing_active["marks_cents"][entered]
    bad_nav = deepcopy(rotated)
    bad_nav["account"]["nav_micro"] += 1
    return dict(initial_e=decision_input("E", start, previous), initial_c=decision_input("C", start, previous),
                retained=retained, rotated=rotated, limited=limited, stale_universe=stale_universe,
                stale_account=stale_account, stale_quote=stale_quote, missing_held=missing_held,
                missing_active=missing_active, bad_nav=bad_nav)
