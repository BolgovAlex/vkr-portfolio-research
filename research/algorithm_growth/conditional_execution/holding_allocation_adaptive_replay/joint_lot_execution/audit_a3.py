"""Проверка A3 из исходной ленты, только до 30.07 включительно."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import replace
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import (
    run,
)
from research.algorithm_growth.conditional_execution.holding_allocation_comparison.allocation import (
    _whole_lots,
)

FEE = D(".0003")


def require(ok, *where):
    if not ok:
        raise ValueError(where)


def load(path):
    return json.loads(path.read_bytes())


def replay_prefix(archive, book, first):
    marks, events, _, clocks, releases, _, halts, trades, *_ = archive.tape
    require(max(clocks) == run.SECOND, "scope")
    orders = [(name, D(q), D(lim)) for name, q, lim in first["package"]["orders"]]
    claims, held, pending = {}, {}, defaultdict(D)
    dated, fills, statuses = [], [], {}
    cash = peak = D(100000)
    fee, turnover = D(0), D(0)
    last = None
    stop = None

    for day in sorted(clocks):
        cash += pending.pop(day, D(0))
        for name in sorted(held.keys() & events.get(day, {}).keys()):
            event = events[day][name]
            if event.basis_failure or event.cash_failure:
                stop = {
                    "day": str(day),
                    "key": name,
                    "reason": event.event_status,
                    "held_units": str(held[name]),
                }
                break
            before, multiplier = held[name], D(str(event.split_ratio))
            require(multiplier > 0, day, name, "split")
            held[name] *= multiplier
            amount = D(str(event.cash_usd))
            due = event.payable_on.date() if amount else None
            if amount:
                claims[name, day] = due, before * amount
            dated.append(
                (
                    str(day),
                    name,
                    event.event_status,
                    before,
                    amount,
                    str(due) if due else None,
                    multiplier,
                )
            )
        if stop:
            break

        prices = {
            name: D(str(value))
            for name, value in marks.loc[pd.Timestamp(day), run.MARK].dropna().items()
        }
        missing = held.keys() - prices.keys()
        if missing:
            name = min(missing)
            quote_status = marks.loc[pd.Timestamp(day), "quote_status"].get(
                name, "missing_fresh_close"
            )
            stop = {
                "day": str(day),
                "key": name,
                "reason": quote_status,
                "held_units": str(held[name]),
            }
            break
        if day == run.FIRST_EXEC:
            for name, qty, limit in orders:
                px, event = prices.get(name), events.get(day, {}).get(name)
                if (day, name) in halts:
                    status = "source_halt_at_close"
                elif (day, name) not in trades:
                    status = "no_independent_positive_volume_on_session"
                elif px is None or (
                    event
                    and (
                        event.basis_failure
                        or event.cash_failure
                        or event.split_ratio != 1
                    )
                ):
                    status = "unknown_price_or_event"
                elif qty > 0 and px > limit or qty < 0 and px < limit:
                    status = "outside_presubmitted_limit"
                elif qty > 0 and cash < qty * px * (1 + FEE):
                    status = "insufficient_settled_cash"
                else:
                    status = "filled"
                    gross = abs(qty) * px
                    commission = gross * FEE
                    fee += commission
                    turnover += gross
                    if qty > 0:
                        cash -= gross + commission
                    else:
                        pending[releases[day]] += gross - commission
                    held[name] = held.get(name, D(0)) + qty
                    if held[name] == 0:
                        del held[name]
                    fills.append((str(day), name, qty, px, commission))
                statuses[name] = status

        for key in [key for key, (due, _) in claims.items() if due <= day]:
            cash += claims.pop(key)[1]
        rights = sum((value for _, value in claims.values()), D(0))
        unsettled = sum(pending.values(), D(0))
        marked = sum((prices[name] * q for name, q in held.items()), D(0))
        nav = cash + unsettled + rights + marked
        peak = max(peak, nav)
        last = {
            "date": str(day),
            "nav_usd": nav,
            "settled_cash_usd": cash,
            "unsettled_sales_usd": unsettled,
            "dividend_receivables_usd": rights,
            "marked_positions_usd": marked,
            "position_count": len(held),
            "receivable_count": len(claims),
        }
        row = next(row for row in book["daily"] if row["date"] == str(day))
        for key, value in last.items():
            require(
                row[key] == value
                if isinstance(value, (str, int))
                else D(row[key]) == value,
                day,
                key,
                "account",
            )
        require(
            abs(D(row["drawdown"]) - (1 - nav / peak)) < D("1e-38"), day, "drawdown"
        )
        if str(day) in book["checkpoints"]:
            require(
                {
                    name: D(q)
                    for name, q in book["checkpoints"][str(day)]["positions"].items()
                }
                == held,
                day,
                "positions",
            )

    expected_stop = book["engine"]["unknown"]
    if stop or expected_stop:
        require(
            stop
            and expected_stop
            and all(str(expected_stop[k]) == str(v) for k, v in stop.items()),
            "first blocker",
            stop,
            expected_stop,
        )
    require(
        fills
        == [
            (day, name, D(q), D(px), D(cost))
            for day, name, q, px, cost in book["fills"]
        ],
        "fills",
    )
    require(
        statuses
        == {
            s["security_id"]: s["status"]
            for s in book["execution"][str(run.FIRST)]["orders"]
        },
        "order statuses",
    )
    require(
        dated
        == [
            (
                r["date"],
                r["security_id"],
                r["status"],
                D(r["opening_lots"]),
                D(r["cash_per_share_usd"]),
                r["payable_on"],
                D(r["split_ratio"]),
            )
            for r in book["dated_rights"]
        ],
        "dated rights",
    )
    if stop is None:
        require(
            claims
            == {
                (x["security_id"], pd.Timestamp(x["ex_date"]).date()): (
                    pd.Timestamp(x["payable_on"]).date(),
                    D(x["receivable_usd"]),
                )
                for x in book["open_dividends"]
            },
            "open rights",
        )
        account = book["accounting"]
        require(
            (fee, turnover)
            == (D(account["fees_usd"]), D(account["traded_notional_usd"])),
            "fees and turnover",
        )
    print(
        json.dumps(
            {
                "ledger": last,
                "held_count": len(held),
                "open_rights": len(claims),
                "fills": len(fills),
                "order_statuses": dict(Counter(statuses.values())),
                "first_blocker": stop,
            },
            default=str,
            ensure_ascii=False,
        )
    )
    return last, held, stop


def signal_inputs(archive, day, held):
    window = archive.windows[day]
    names = window[0]
    signals = archive.tape[2][day].set_index("security_id", verify_integrity=True)
    closing = archive.tape[0].loc[pd.Timestamp(day), run.MARK]
    prices = {
        name: D(
            str(
                closing[name]
                if name in held
                else signals.at[name, "close_nominal_candidate_usd"]
            )
        )
        for name in sorted(set(names) | set(held))
    }
    cfg = archive.config
    context = run.p19.ANNUAL.year.retry_certified_design(
        window, archive.rule, cfg, archive.design_seeds[day], []
    )
    receipt = run.p19.verify_draws(
        archive.design_seeds[day], archive.risk_seeds[day], context, cfg
    )
    return prices, context, receipt


def stopped_enumeration(mark, caps, groups, targets, limits, target, slack, cash):
    """Сверить точку остановки, не посещая узел после лимита."""
    cache = {}
    bits = 1
    for i in reversed(range(len(mark))):
        bound = (1 << (target + 1)) - 1
        step = mark[i]
        support = 0
        for q in range(min(caps[i], target // step) + 1):
            support |= bits << (q * step)
        bits = support & bound
        cache[i, 0] = bits
    cache[len(mark), 0] = 1
    visited = candidates = rejected = 0

    def walk(i, remain, spent, held_reserve):
        nonlocal visited, candidates, rejected
        if visited == 2_000_000:
            return False
        visited += 1
        if any(spent[g] > targets[g] + slack for g in (0, 1)):
            return True
        if i == len(mark):
            if not remain and all(abs(spent[g] - targets[g]) <= slack for g in (0, 1)):
                candidates += 1
                rejected += held_reserve > cash
            return True
        for q in range(min(caps[i], remain // mark[i]) + 1):
            value = q * mark[i]
            remaining = remain - value
            if cache[i + 1, 0] >> remaining & 1:
                updated = list(spent)
                updated[groups[i]] += value
                if not walk(
                    i + 1, remaining, updated, held_reserve + q * limits[i] * (1 + FEE)
                ):
                    return False
        return True

    for amount in range(target - slack, target + 1):
        if cache[0, 0] >> amount & 1 and not walk(0, amount, [0, 0], D(0)):
            return visited, candidates, rejected, amount
    raise ValueError("Без независимой остановки на лимите")


def audit_blocked_selection(archive, frozen, last, held, state):
    second = load(frozen / "second-decision.json")
    saved = second["signal"]
    day = run.SECOND
    prices, context, draws = signal_inputs(archive, day, held)
    nav, cash = last["nav_usd"], last["settled_cash_usd"]
    band = D(archive.settings["limit_band"])
    require(
        prices == {k: D(v) for k, v in saved["prices"].items()}
        and held == {k: D(v) for k, v in saved["held"].items()}
        and (nav, cash, band, str(day), archive.risk_seeds[day])
        == (
            D(saved["nav"]),
            D(saved["cash"]),
            D(saved["band"]),
            saved["day"],
            saved["seed"],
        ),
        "30.07 signal pricing and holdings",
    )
    require(draws == second["scenarios"], "30.07 scenario hashes and nonoverlap")
    seed = archive.risk_seeds[day]
    profile, cfg, gate = archive.profile, archive.config, run.GATE
    with (
        archive.rights.adapt(),
        patch.object(
            gate,
            "independent_assess",
            run.p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        native = run.p19.ANNUAL.bounded_orders(
            profile, cfg, {seed: day}, D(".20"), archive.grid
        )
        _, original, audit = native(
            context,
            profile,
            cfg,
            "equal",
            held,
            prices,
            nav,
            cash,
            FEE,
            band,
            archive.grid,
            seed,
        )
        require(audit["status"] == run.PASSED, "native admission")
        sales = [(k, q, L) for k, q, L in original if q < 0]
        buy_rows = sorted((k, q, L) for k, q, L in original if q > 0)
        ids, original_lots, limits = zip(*buy_rows, strict=True)
        marks = [prices[k] for k in ids]
        target = (
            sum((m * q for m, q in zip(marks, original_lots, strict=True)), D(0))
            * D(".75")
        ).quantize(D(".01"), rounding="ROUND_FLOOR")
        base, _ = _whole_lots(
            [Fraction(q) * Fraction(3, 4) for q in original_lots],
            list(map(Fraction, marks)),
            Fraction(target),
            ids,
        )
        control = tuple(
            sales
            + [(k, D(q), L) for k, q, L in zip(ids, base, limits, strict=True) if q]
        )
        expected = tuple((k, D(q), D(L)) for k, q, L in second["reference"]["orders"])
        require(control == expected, "S orders from primary source")
        weights = {k: D(w) for k, w in second["reference"]["weights"].items()}
        package = (weights, prices, held, nav, cash, FEE, band)
        require(
            tuple(gate.replay.nominal_orders(*package))
            == tuple(gate.replay.independent_orders(*package))
            == expected,
            "both nominal generators for S",
        )
    fixed_risk(archive, day, context, prices, held, nav, cash, second["reference"])
    marks_cents = [int(m * 100) for m in marks]
    require(
        all(D(c) / 100 == m for c, m in zip(marks_cents, marks, strict=True)),
        "marks precision",
    )
    ordered = sorted(
        range(len(ids)), key=lambda i: (marks_cents[i] * original_lots[i], ids[i])
    )
    small = set(ordered[: len(ids) // 2])
    groups = [int(i not in small) for i in range(len(ids))]
    caps = [
        min(int(q), max(x * m for x, m in zip(base, marks_cents, strict=True)) // price)
        for q, price in zip(original_lots, marks_cents, strict=True)
    ]
    totals = [
        sum(q * m for q, m, g in zip(base, marks_cents, groups, strict=True) if g == i)
        for i in (0, 1)
    ]
    target_cents = sum(totals)
    slack = target_cents // 50
    computed = stopped_enumeration(
        marks_cents, caps, groups, totals, limits, target_cents, slack, cash
    )
    receipt = second["selection"]
    roster, history, law = context[:3]
    columns = [roster.index(key) for key in ids]
    history = history[:, columns]
    law = law[:, columns]
    logs = np.diff(np.log(history), axis=0)
    segments = logs[np.arange(len(law))[:, None] + np.arange(21)]
    factors = np.exp(segments[:, 0] + (np.log1p(law) - segments.sum(axis=1)) / 21)
    distance = np.abs(
        factors
        - np.asarray(
            [
                float(Fraction(L) / Fraction(m))
                for m, L in zip(marks, limits, strict=True)
            ]
        )
    )
    boundary = receipt["limit_boundary"]
    require(
        distance.size == boundary["start_instrument_pairs"]
        and int((distance <= 1e-12).sum()) == boundary["pairs_within_tolerance"] == 0
        and float(distance.min()) == boundary["min_absolute_g1_threshold_distance"],
        "P34 limit comparison",
    )
    require(
        computed[:3]
        == tuple(
            receipt[k] for k in ("visited_nodes", "enumerated_vectors", "cash_rejected")
        ),
        "search counters",
        computed,
        receipt,
    )
    require(
        (target_cents, slack, totals)
        == (
            receipt["target_cents"],
            receipt["allowance_cents"],
            receipt["group_budget_cents"],
        ),
        "search budgets",
    )
    require(
        state["blocker"] == "node_limit"
        and not receipt["complete"]
        and receipt["status"] == "incomplete",
        "first selection blocker",
    )
    require(
        not any(
            (frozen / name).exists()
            for name in (
                "second-admission.json",
                "second-inputs.json",
                "second-window.npy",
            )
        ),
        "no admission/freeze",
    )
    print(
        json.dumps(
            {
                "node_limit": computed[0],
                "partial_vectors": computed[1],
                "cash_rejected": computed[2],
                "interrupted_marked_cents": computed[3],
                "first_blocker": "node_limit",
                "signal_price_keys": len(prices),
                "scenario_shape": list(context[1].shape),
                "scenario_hashes": draws,
                "target_cents": target_cents,
                "group_budget_cents": totals,
                "S_orders": len(expected),
                "S_sales": len(sales),
                "S_generators_equal": True,
                "S_design_and_independent_risk": "passed",
                "JMF_admission": "not_reached",
            },
            ensure_ascii=False,
        )
    )


def fixed_risk(archive, day, context, prices, held, nav, cash, batch):
    gate = run.GATE
    source_risk = run.p19.cash_prefix.DEVELOPMENT.active_independent_assess
    names, history, law, covariance, _, design, _ = context
    profile, cfg = archive.profile, archive.config
    orders = tuple((k, D(q), D(limit)) for k, q, limit in batch["orders"])
    weights = {k: D(w) for k, w in batch["weights"].items()}
    band = D(archive.settings["limit_band"])
    compiled = (weights, prices, held, nav, cash, FEE, band)
    with archive.rights.adapt():
        require(
            tuple(gate.replay.nominal_orders(*compiled))
            == tuple(gate.replay.independent_orders(*compiled))
            == orders,
            day,
            "generators",
        )
    states = gate.projected(held, prices, nav, cash, orders, FEE)
    risk_design = gate.assess(design, names, covariance, states, profile)
    risk_check = source_risk(
        names, history, law, covariance, states, profile, cfg, archive.risk_seeds[day]
    )
    require(
        gate.all_admissible(risk_design, profile, cfg, False)
        and gate.all_admissible(risk_check, profile, cfg, True),
        day,
        "risk limits",
    )
    saved = batch["audit"]
    require(saved["status"] == run.PASSED, day, "receipt admission")


def verify_artificial_continuations(source, day):
    marks, events, frames, clocks, releases, quotes, halts, trades, *rest = source.tape
    reference = source.through(day)
    future = run.FIRST_EXEC if day == run.FIRST else run.SECOND_EXEC
    key = source.windows[day][0][0]
    for name in ("price", "trade", "event"):
        changed_marks, changed_events, changed_halts, changed_trades = (
            marks,
            events,
            halts,
            trades,
        )
        if name == "price":
            extension = marks.loc[[(pd.Timestamp(day), key)]].copy()
            extension.index = pd.MultiIndex.from_tuples(
                [(pd.Timestamp(future), key)], names=marks.index.names
            )
            extension[run.MARK] = 123456.78
            changed_marks = pd.concat([marks, extension]).sort_index()
        elif name == "trade":
            changed_halts, changed_trades = (
                set(halts) | {(future, key)},
                set(trades) - {(future, key)},
            )
        else:
            changed_events = {
                **events,
                future: {key: SimpleNamespace(cash_failure=True, source="synthetic")},
            }
        tape = (
            changed_marks,
            changed_events,
            frames,
            clocks,
            releases,
            quotes,
            changed_halts,
            changed_trades,
            *rest,
        )
        cutoff = replace(source, tape=tape).through(day)
        pd.testing.assert_frame_equal(cutoff.tape[0], reference.tape[0])
        require(
            cutoff.tape[1] == reference.tape[1]
            and cutoff.tape[6:8] == reference.tape[6:8]
            and np.array_equal(cutoff.windows[day][1], reference.windows[day][1]),
            day,
            name,
            "synthetic future isolation",
        )
    print(
        json.dumps(
            {"cutoff": str(day), "artificial_price_trade_event": "passed"},
            ensure_ascii=False,
        )
    )


def achieved_first_risk(source, book, context):
    day = str(run.FIRST_EXEC)
    point = book["checkpoints"][day]
    nav = D(point["nav_usd"])
    close = source.tape[0].loc[pd.Timestamp(day), run.MARK]
    weights = {
        key: float(D(q) * D(str(close[key])) / nav)
        for key, q in point["positions"].items()
    }
    states = {
        "achieved": {
            "weights": weights,
            "nav_after_marked_cost": nav,
            "settled_cash_after": D(point["settled_cash_usd"]),
        }
    }
    names, history, law, covariance = context[:4]
    assessor = run.p19.cash_prefix.DEVELOPMENT.active_independent_assess
    risk = assessor(
        names,
        history,
        law,
        covariance,
        states,
        source.profile,
        source.config,
        source.risk_seeds[run.FIRST],
    )
    recorded = book["decisions"][str(run.FIRST)]["after_trade"]
    require(
        weights == recorded["weights"]
        and risk["achieved"] == recorded["independent_risk"]
        and recorded["fixed_target_passed"]
        and run.GATE.all_admissible(risk, source.profile, source.config, True),
        day,
        "achieved risk",
    )
    print(json.dumps({"date": day, "achieved_M05": "passed"}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", required=True, type=Path)
    args = parser.parse_args()
    state = load(args.frozen / "result.json")
    first = load(args.frozen / "first-decision.json")
    book = load(args.frozen / "common-book.json")
    with (
        localcontext() as ctxt,
        threadpool_limits(limits=1),
        run.archive_feed() as read,
    ):
        ctxt.prec = 40
        source_first = read(run.FIRST)
        verify_artificial_continuations(source_first, run.FIRST)
        initial_prices, first_context, draws = signal_inputs(
            source_first, run.FIRST, {}
        )
        require(
            initial_prices == {k: D(v) for k, v in first["signal"]["prices"].items()}
            and draws == state["scenarios"][str(run.FIRST)],
            "30.06 source prices/scenarios",
        )
        fixed_risk(
            source_first,
            run.FIRST,
            first_context,
            initial_prices,
            {},
            D(100000),
            D(100000),
            first["package"],
        )
        source = read(run.SECOND)
        require(
            [row["date"] for row in book["daily"]] == sorted(map(str, source.tape[3])),
            "daily calendar",
        )
        last, held, stop = replay_prefix(source, book, first)
        require(
            state["status"] == "blocked_selection", "unexpected stage", state["status"]
        )
        require(
            stop is None and last["date"] == str(run.SECOND), "incomplete common prefix"
        )
        verify_artificial_continuations(source, run.SECOND)
        achieved_first_risk(source, book, first_context)
        audit_blocked_selection(source, args.frozen, last, held, state)


if __name__ == "__main__":
    main()
