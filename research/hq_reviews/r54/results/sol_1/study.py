"""Применение модуля позиций к срезам и отдельным маскам"""

from dataclasses import dataclass
from fractions import Fraction

from .bounds import Delta, Space, bound_row
from .bridge import CENT, FEE_UNIT, MODELS, SCOPE, PositionResult, positions
from .inputs import METHODS, check


@dataclass(frozen=True)
class Snapshot:
    deal: PositionResult
    values: dict[str, int]
    nav: int
    closing_cash: int
    closing_rights: int


def snapshot(folder, model, method, base, marks, money, policy="PLAN_CLOSE"):
    check(method in METHODS and policy in ("PLAN_CLOSE", "KEEP"), "неподдерживаемая версия или учет FE")
    deal = positions(folder, model, base if method == "LOCKED" else marks, marks)
    values = {sid: amount * marks.get(sid, 0) * CENT for sid, amount in deal["holdings"].items()}
    transferred = money.fe if policy == "PLAN_CLOSE" else 0
    cash = money.cash - deal["buy_micro"] + transferred
    rights = money.old + money.new - transferred
    nav = cash + deal["sales_micro"] + rights + deal["equity_micro"]
    check(sum(values.values()) == deal["equity_micro"] and nav > 0 and min(cash, rights) >= 0,
          f"не сходится баланс снимка {model}")
    return Snapshot(deal, values, nav, cash, rights)


def failed_issues(snapshot_value, book):
    return tuple(sid for sid, packet in book.items() if packet.required_exit and snapshot_value.deal["holdings"][sid] > 0)


def single_corrections(folder, key, base, editions, book, money, original):
    model, method = key["model"], key["method"]
    rows, deltas = [], []
    for edit in editions:
        sid = edit.sid
        edited = snapshot(folder, model, method, base, base | {sid: edit.corrected}, money)
        local_delta = edited.values.get(sid, 0) - original.values.get(sid, 0)
        check(edited.deal["equity_micro"] - original.deal["equity_micro"] == local_delta
              and all(value == original.values[name] for name, value in edited.values.items() if name != sid),
              f"поправка затронула другую позицию {model} {sid}")
        deltas.append(Delta(sid, edited.nav - original.nav, local_delta))
        held = book[sid].held if sid in book else 0
        old_after = original.deal["holdings"].get(sid, 0)
        new_after = edited.deal["holdings"].get(sid, 0)
        old_failed = failed_issues(original, book)
        new_failed = failed_issues(edited, book)
        corrected_trade = edit.initial if method == "LOCKED" else edit.corrected
        fee_initial = FEE_UNIT * abs(old_after - held) * edit.initial
        fee_corrected = FEE_UNIT * abs(new_after - held) * corrected_trade
        check(fee_corrected - fee_initial == edited.deal["fees_micro"] - original.deal["fees_micro"],
              f"поправка затронула комиссию другой позиции {model} {sid}")
        rows.append(dict(
            **key, tick=edit.tick, security_id=sid, initial_cents=edit.initial, corrected_cents=edit.corrected,
            signed_fill_initial=old_after - held, signed_fill_corrected=new_after - held,
            after_initial=old_after, after_corrected=new_after, failed_initial=sid in old_failed,
            failed_corrected=sid in new_failed, exit_remaining_initial=old_after if sid in old_failed else 0,
            exit_remaining_corrected=new_after if sid in new_failed else 0,
            fee_initial_micro=fee_initial, fee_corrected_micro=fee_corrected, fee_delta_micro=fee_corrected - fee_initial,
            equity_delta_micro=local_delta, nav_delta_micro=edited.nav - original.nav,
        ))
    return rows, Space(original.nav, original.deal["equity_micro"], original.values, tuple(deltas))


def changes_for(key, rows, editions):
    changes = []
    for field in ("fills", "failed_exits", "violation80", "violation10"):
        transition = next(((old, new) for old, new in zip(rows, rows[1:]) if old[field] != new[field]), None)
        if transition:
            old, new = transition
            tick = new["tick"]
            changes.append(dict(
                **key, field=field, status="CHANGED", tick=tick, correction=editions[tick - 1].sid,
                before=old[field], after=new[field], nav_jump_micro=new["nav_micro"] - old["nav_micro"],
                slack80_jump_micro=new["slack80_micro"] - old["slack80_micro"],
                slack10_jump_micro=new["slack10_micro"] - old["slack10_micro"],
            ))
        else:
            changes.append(dict(
                **key, field=field, status="UNCHANGED", tick=None, correction=None,
                before=rows[0][field], after=rows[-1][field], nav_jump_micro=None,
                slack80_jump_micro=None, slack10_jump_micro=None,
            ))
    return changes


def calculate(folder, editions, books, money):
    initial = {edit.sid: edit.initial for edit in editions}
    tables = {name + ".csv": [] for name in ("exposure", "first_changes", "corrections", "bounds", "policy_bridge")}
    locked_nav = {}
    for model in MODELS:
        book, _, _ = books[model]
        for method in METHODS:
            key = dict(scope=SCOPE, model=model, method=method, policy="PLAN_CLOSE")
            original = snapshot(folder, model, method, initial, initial, money[model])
            corrections, space = single_corrections(folder, key, initial, editions, book, money[model], original)
            tables["corrections.csv"].extend(corrections)
            tables["bounds.csv"].extend(dict(**key, **bound_row(space, limit)) for limit in ("80", "10"))
            time_rows = []
            for tick in range(20):
                marks = {edit.sid: edit.corrected if edit.tick <= tick else edit.initial for edit in editions}
                state = snapshot(folder, model, method, initial, marks, money[model])
                deal = state.deal
                keep_cash = state.closing_cash - money[model].fe
                keep_rights = state.closing_rights + money[model].fe
                check(state.nav == keep_cash + keep_rights + deal["sales_micro"] + deal["equity_micro"],
                      f"перенос FE меняет NAV {model} {method} {tick}")
                if tick in (0, 19):
                    for policy, cash, rights in (("PLAN_CLOSE", state.closing_cash, state.closing_rights),
                                                 ("KEEP", keep_cash, keep_rights)):
                        tables["policy_bridge.csv"].append(dict(
                            scope=SCOPE, model=model, method=method, policy=policy, tick=tick,
                            cash_micro=cash, rights_micro=rights, pending_micro=deal["sales_micro"], nav_micro=state.nav,
                        ))
                largest = max(state.values.values())
                sid = min(name for name, value in state.values.items() if value == largest)
                eq = deal["equity_micro"]
                slack80 = Fraction(4 * state.nav - 5 * eq, 5)
                slack10 = Fraction(state.nav - 10 * largest, 10)
                exits = failed_issues(state, book)
                check(len(exits) == deal["failed_exits"] and
                      (space.equity_rule().at(range(tick)), space.at(range(tick))) ==
                      (slack80 * 5, (slack10 * 10, sid)), f"не сходится маска на срезе {model} {method} {tick}")
                if method == "LOCKED":
                    locked_nav[model, tick] = state.nav
                time_rows.append(dict(
                    **key, tick=tick, fills=deal["fills"], failed_exits=deal["failed_exits"],
                    failed_issue_keys=" ".join(exits), equity_micro=eq, nav_micro=state.nav,
                    nav_delta_locked_micro=state.nav - locked_nav[model, tick],
                    slack80_micro=slack80, slack10_micro=slack10, slack10_issue=sid,
                    violation80=slack80 < 0, violation10=slack10 < 0,
                ))
            tables["exposure.csv"].extend(time_rows)
            tables["first_changes.csv"].extend(changes_for(key, time_rows, editions))
    return tables
