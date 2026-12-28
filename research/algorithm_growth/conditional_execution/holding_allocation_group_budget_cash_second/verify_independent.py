"""Восстановить обе книги P17, включая заявки, денежные потоки и условный допуск"""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, getcontext
from hashlib import sha256
from pathlib import Path
import json
import numpy as np
import pandas as pd
import replay as annual
from threadpoolctl import threadpool_limits
from research.algorithm_growth.conditional_execution.holding_allocation_lot_budget.verify_independent import (
    risk,
)

getcontext().prec = 50
FEE = D(".0003")
ZERO = D(0)
MONEY = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd", "marked_positions_usd")


def read(f):
    return json.loads(f.read_bytes())


def digest(f):
    return sha256(f.read_bytes()).hexdigest()


def dmap(m):
    return {k: D(v) for k, v in m.items()}


def canonical(x):
    return sha256(json.dumps(x, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def stress_weights(positions, prices, nav, cash, orders, report):
    vectors = {}
    for mask in ("all_fills", "no_sales", "no_buys", "no_fills"):
        qty = positions.copy()
        post = nav
        available = cash
        for n, (q, limit) in orders.items():
            if mask == "no_fills" or (q > 0 and mask == "no_buys") or (q < 0 and mask == "no_sales"):
                continue
            qty[n] += q
            commission = abs(q) * limit * FEE
            post -= q * (limit - prices[n]) + commission
            if q > 0:
                available -= q * limit + commission
        sr = report["submitted_design_states"][mask]
        assert post == D(sr["projected_nav_usd"]) and available == D(sr["projected_settled_cash_usd"])
        vectors[mask] = {n: float(v * prices[n] / post) for n, v in qty.items() if v}
    return vectors


def verify_risk(hist, law, roster, scen, vectors, refs):
    included = sorted(set().union(*(v.keys() for v in vectors.values())))
    indices = [roster.index(n) for n in included]
    H = hist[:, indices]
    L = law[:, indices]
    tags = list(vectors)
    W = np.array([[vectors[tag].get(k, 0) for tag in tags] for k in included])
    centered = L - L.mean(0)
    vols = np.sqrt(12 * ((centered @ W) ** 2).mean(0))
    sessions = np.arange(1, 22)
    for label, num, seed in [
        ("design", 768, scen["selection_seed"]),
        ("independent", 4096, scen["evaluation_seed"]),
    ]:
        if label == "design":
            starts = np.random.default_rng(seed).integers(0, len(law), (num, 12))
            assert canonical(starts.tolist()) == scen["selection_sha256"]
            streams = np.array_split(starts, 3)
        else:
            streams = [np.random.default_rng(seed + j).integers(0, len(law), (256, 12)) for j in range(16)]
        chunks = []
        for draws in streams:
            accumulated = np.ones((len(draws), len(indices)))
            steps = []
            for s in draws.T:
                actual = H[s[:, None] + sessions] / H[s, None]
                correction = (1 + L[s]) / actual[:, -1]
                traj = actual * correction[:, None] ** (sessions[None, :, None] / 21)
                steps.append((accumulated[:, None] * traj - 1) @ W)
                accumulated *= 1 + L[s]
            chunks.append(np.concatenate(steps, axis=1))
        changes = np.concatenate(chunks)
        for j, tag in enumerate(tags):
            if label not in refs[tag]:
                continue
            got, rank = risk(changes[:, :, j], vols[j], W[:, j])
            report = refs[tag][label]
            for k, v in got.items():
                assert abs(v - report[k]) < 2e-11, (label, tag, k, v, report[k])
            assert got["expected_shortfall"] <= 0.1 and got["annualized_volatility"] <= 0.15
            assert (
                got["tail_drawdown_constraint_value"] <= 0.15
                and got["largest_weight"] <= 0.1
                and got["risky_weight"] <= 0.8
            )
            if label == "independent":
                assert got["var_upper_95"] <= 0.1


def main(stage):
    h = stage.parent
    plan = read(stage / "protocol.json")
    out = read(stage / "result.json")
    case = plan["case"]
    assert (
        digest(stage / "protocol.json")
        == out["protocol_sha256"]
        == "916d0a53731303fb67c9f3c9b23e25ff7654a413406309ccce93a46b59bb1b29"
    )
    assert digest(stage / "result.json") == "d3bbc967c209b4fbb029bd13ae46eef4dc425244d0adf8bb3a69462a1b139cb2"
    folders = {
        "p4": h / "holding_allocation_cash_prefix",
        "p6": h / "holding_allocation_sale_settlement",
        "p16": h / "holding_allocation_group_budget_cash_execution",
    }
    for key, v in plan.items():
        if not key.endswith("_sha256"):
            continue
        folder, member = key.split("_", 1)
        f = "run.py" if "runner" in member else member.removesuffix("_sha256") + ".json"
        assert digest(folders[folder] / f) == v
    prior = read(folders["p16"] / "result.json")
    p4 = read(folders["p4"] / "result.json")
    assert (
        out["status"] == "complete"
        and not out["native_risk_flags"]
        and out["comparison_direction"] == "p15_minus_p5"
    )
    dt = date.fromisoformat
    initial = D(case["starting_nav_and_settled_cash_usd"])
    first, day1, second, last = map(
        dt, [case[k] for k in ("first_signal", "first_execution", "second_signal", "second_execution")]
    )
    tape, windows, *_ = annual.native_inputs(
        first, date(2021, 12, 31), read(Path("research/stages/s06/scenarios/protocol.json"))
    )
    raw, events, signals, clock, release, _, halts, traded, *_ = tape
    days = [d for d in clock if first <= d <= last]
    assert len(days) == 21 and days[:2] == [first, day1] and days[-2:] == [second, last]
    assert str(last) == case["last_mark"] and case["access"] == "base" and case["regime"] == 1
    src = p4["source"]
    assert src["calendar"] == [str(d) for d in days] and out["scenarios"] == p4["scenarios"]
    benchfile = Path(read(annual.HERE / "price_protocol.json")["benchmark"])
    assert (
        digest(benchfile) == src["benchmark_sha256"]
        and digest(annual.HERE / "calibration.json") == src["market_calibration_sha256"]
    )
    benchmark = pd.read_csv(benchfile, parse_dates=["date"]).set_index("date").adjusted_close
    recent = read(annual.HERE / "calibration.json")["regimes"][1]["levels"]
    scale = {
        d: recent[i] / (float(benchmark.loc[pd.Timestamp(d)]) / float(benchmark.loc[pd.Timestamp(first)]))
        for i, d in enumerate(days)
    }

    def adjusted(v, day):
        return D(str(float(np.round(v * scale[day], 2)) if scale[day] != 1 else v))

    def quote(n, day):
        return adjusted(raw.at[(pd.Timestamp(day), n), "nominal_close_candidate_usd"], day)

    roster, history_native = windows[second]
    history_dates = benchmark.loc[: pd.Timestamp(second)].tail(len(history_native)).index
    hist = history_native * np.array([scale.get(stamp.date(), 1.0) for stamp in history_dates])[:, None]
    assert len(roster) == 334
    signal_frame = signals[second].set_index("security_id")["close_nominal_candidate_usd"]
    prices = {n: adjusted(signal_frame[n], second) for n in roster}
    # Равномерная цель при нулевой начальной позиции LP: r + 0,8*fee*r <= 0,8
    raw_total = D(".8") / (1 + D(".8") * FEE)
    per_name = raw_total * D(case["target_equity_cap"]) / len(roster)
    second_scen = p4["scenarios"][str(second)]
    rule = read(Path("research/stages/s06/scenarios/protocol.json"))
    law = annual.GATE.replay.blocks(hist, rule, recent=False)
    assert sha256(law.astype("<f8").tobytes()).hexdigest() == second_scen["law_sha256"]
    all_states = {}
    risk_vectors = {}
    risk_refs = {}
    second_orders = {}
    books_report = {}
    for arm, book in out["books"].items():
        old = prior["books"][arm]
        key = str(first)
        assert old["execution"][key] == book["execution"][key] and old["daily"] == book["daily"][:2]
        for d, row in old["checkpoints"].items():
            assert row == book["checkpoints"][d]
        assert old["fills"] == [x for x in book["fills"] if x[0] == str(day1)]
        assert old["decisions"][key] == book["decisions"][key]
        pending = {day1: {n: (D(q), D(l)) for n, q, l in prior["source_batches"][arm]["orders"]}}
        positions = Counter()
        cash = initial
        accrued = []
        paid_claims = 0
        unsettled = defaultdict(D)
        totals = Counter()
        issued = []
        sale_log = defaultdict(list)
        fills = []
        states = {}
        decision = book["decisions"][str(second)]
        for day, row in zip(days, book["daily"], strict=True):
            assert row["date"] == str(day)
            today_release = unsettled.pop(day, ZERO)
            cash += today_release
            totals["released_net_sale_proceeds_usd"] += today_release
            for n, e in events.get(day, {}).items():
                q = positions[n]
                if not q:
                    continue
                assert e.split_ratio == 1 and not e.basis_failure and not e.cash_failure
                if e.cash_usd:
                    per = D(str(e.cash_usd))
                    due = e.payable_on.date()
                    amount = per * q
                    assert e.event_type == "dividends"
                    issued.append((str(day), n, q, per, str(due)))
                    accrued.append((n, day, due, amount))
                    totals["accrued_dividends_usd"] += amount
            if day in pending:
                signal_day = first if day == day1 else second
                batch = pending[day]
                expected = book["execution"][str(signal_day)]
                records = {r["security_id"]: r for r in expected["orders"]}
                assert (
                    set(records) == set(batch)
                    and len(records) == len(expected["orders"])
                    and expected["scheduled_close"] == str(day)
                )
                for n, (q, lim) in sorted(batch.items()):
                    px = quote(n, day)
                    r = records[n]
                    assert (day, n) in traded and (day, n) not in halts
                    assert (D(r["lots"]), D(r["limit_usd"]), D(r["modeled_close_usd"])) == (q, lim, px)
                    assert r["native_trade_access"] and not r["source_halt"]
                    if (q > 0 and px > lim) or (q < 0 and px < lim):
                        assert r["status"] == "outside_presubmitted_limit" and r["fee_usd"] is None
                        continue
                    gross = abs(q) * px
                    fee = gross * FEE
                    assert r["status"] == "filled" and D(r["fee_usd"]) == fee
                    if q > 0:
                        assert cash >= gross + fee
                        cash -= gross + fee
                        totals["cumulative_gross_buys_usd"] += gross
                        totals["cumulative_buy_fees_usd"] += fee
                    else:
                        assert positions[n] >= -q and release[day] > day
                        unsettled[release[day]] += gross - fee
                        sale_log[str(release[day])].append((str(day), n, gross - fee))
                        totals["cumulative_gross_sales_usd"] += gross
                        totals["cumulative_sale_fees_usd"] += fee
                    positions[n] += q
                    if not positions[n]:
                        del positions[n]
                    fills.append((str(day), n, q, px, fee))
            due = [a for _, _, d, a in accrued if d == day]
            paid = sum(due, ZERO)
            cash += paid
            paid_claims += len(due)
            totals["paid_dividends_usd"] += paid
            accrued = [r for r in accrued if r[2] > day]
            marked = sum((q * quote(n, day) for n, q in positions.items()), ZERO)
            claims = sum((r[3] for r in accrued), ZERO)
            sale = sum(unsettled.values(), ZERO)
            money = dict(zip(MONEY, (cash, sale, claims, marked)))
            nav = sum(money.values())
            assert all(D(row[k]) == v for k, v in money.items()) and nav == D(row["nav_usd"])
            assert len(positions) == row["position_count"] and len(accrued) == row["receivable_count"]
            states[day] = dict(nav=nav, positions=dict(positions), money=money, flows=dict(totals))
            if str(day) in book["checkpoints"]:
                assert dmap(book["checkpoints"][str(day)]["positions"]) == positions
            if day == second:
                assert (
                    D(decision["signal_nav_usd"]) == nav and D(decision["settled_cash_on_signal_usd"]) == cash
                )
                assert (
                    dmap(decision["signal_positions"]) == positions
                    and decision["status"] == "passed_design_and_independent_checks"
                )
                assert abs(D(str(decision["raw_equity_fraction"])) - raw_total) < D("1e-14")
                assert all(
                    abs(D(w) - per_name) < D("1e-17") for w in decision["native_target_weights"].values()
                )
                assert set(decision["native_target_weights"]) == set(roster) and D(
                    str(decision["submitted_fraction"])
                ) == D(".2")
                assert all(prices[n] == D(v) for n, v in decision["signal_marks_usd"].items())
                orders = {}
                for n in roster:
                    q = D(int(per_name * nav / prices[n])) - positions[n]
                    if q:
                        lim = (prices[n] * (D("1.05") if q > 0 else D(".95"))).quantize(
                            D(".01"), rounding=ROUND_FLOOR if q > 0 else ROUND_CEILING
                        )
                        orders[n] = q, lim
                assert cash >= sum(q * lim * (1 + FEE) for q, lim in orders.values() if q > 0)
                assert decision["design_grid"] == [
                    {"fraction": 0.2, "orders": len(orders), "design_pass": True}
                ]
                pending[last] = orders
                second_orders[arm] = orders
                projected = stress_weights(positions, prices, nav, cash, orders, decision)
                for mask, weights in projected.items():
                    tag = arm + "_" + mask
                    risk_vectors[tag] = weights
                    risk_refs[tag] = {
                        "design": decision["submitted_design_states"][mask],
                        "independent": decision["independent_candidate_before_fallback"][mask],
                    }
            if day == last:
                after = decision["after_trade"]
                assert (
                    after["fixed_target_passed"]
                    and D(after["nav_usd"]) == nav
                    and dmap(after["positions"]) == positions
                )
                weights = {n: float(q * quote(n, day) / nav) for n, q in positions.items()}
                assert all(abs(float(after["weights"][n]) - v) < 1e-14 for n, v in weights.items())
                tag = arm + "_achieved"
                risk_vectors[tag] = weights
                risk_refs[tag] = {"independent": after["independent_risk"]}
        assert sorted(fills) == sorted((d, n, D(q), D(px), D(f)) for d, n, q, px, f in book["fills"])
        assert sorted(issued) == sorted(
            (r["date"], r["security_id"], D(r["opening_lots"]), D(r["cash_per_share_usd"]), r["payable_on"])
            for r in book["dated_rights"]
        )
        assert {d: sorted(v) for d, v in sale_log.items()} == {
            d: sorted((r["execution_day"], r["security_id"], D(r["net_sale_receivable_usd"])) for r in v)
            for d, v in book["sale_proceeds_by_release"].items()
        }
        assert sorted((n, str(ex), str(due), a) for n, ex, due, a in accrued) == sorted(
            (r["security_id"], r["ex_date"], r["payable_on"], D(r["receivable_usd"]))
            for r in out["ending_dividend_claims"][arm]
        )
        assert (
            book["accounting"]["released_dividend_claims"] == paid_claims
            and book["accounting"]["independent_signal_batches"] == 2
            and book["accounting"]["independent_daily_nav_marks"] == 21
        )
        all_states[arm] = states
        trades = [r for r in fills if r[0] == str(last)]
        second_q = list(second_orders[arm].values())
        summary = out["second_execution_comparison"]["summary"][arm]
        assert [
            D(summary[k])
            for k in (
                "buy_orders",
                "sale_orders",
                "purchases_filled",
                "sales_filled",
                "buy_lots",
                "sale_lots",
                "purchased_lots",
                "sold_lots",
            )
        ] == [
            sum(q > 0 for q, _ in second_q),
            sum(q < 0 for q, _ in second_q),
            sum(r[2] > 0 for r in trades),
            sum(r[2] < 0 for r in trades),
            sum(q for q, _ in second_q if q > 0),
            sum(-q for q, _ in second_q if q < 0),
            sum(r[2] for r in trades if r[2] > 0),
            sum(-r[2] for r in trades if r[2] < 0),
        ]
        books_report[arm] = {
            "second_orders": len(second_q),
            "second_filled_names": len(trades),
            "second_sell_fills": sum(r[2] < 0 for r in trades),
            "ending_money": states[last]["money"],
            "ending_nav": states[last]["nav"],
            "ending_positions": len(states[last]["positions"]),
            "ending_dividend_claim_count": len(accrued),
            "total_released_dividends": totals["paid_dividends_usd"],
        }
    observed_second = {
        tag: {r["security_id"]: r for r in book["execution"][str(second)]["orders"]}
        for tag, book in out["books"].items()
    }
    names = sorted(set(second_orders["p5"]) | set(second_orders["p15"]))
    expected_changes = [
        {"security_id": n, **{tag: observed_second[tag].get(n) for tag in second_orders}}
        for n in names
        if observed_second["p5"].get(n) != observed_second["p15"].get(n)
    ]
    assert out["second_execution_comparison"]["different_names"] == expected_changes
    with threadpool_limits(1):
        verify_risk(hist, law, roster, second_scen, risk_vectors, risk_refs)
    diffs = {}
    for day in (day1, second, last):
        actual = out["checkpoint_comparison"][str(day)]
        base, cand = [all_states[tag][day] for tag in ("p5", "p15")]
        delta = {k: cand["money"][k] - v for k, v in base["money"].items()}
        assert (
            dmap(actual["nav_components_delta_usd"]) == delta
            and D(actual["nav_delta_usd"]) == sum(delta.values()) == cand["nav"] - base["nav"]
        )
        for tag, v in [("p5", base), ("p15", cand)]:
            assert all(v["flows"].get(k, 0) == D(a) for k, a in actual[tag + "_cash_flows"].items())
        assert all(
            cand["flows"].get(k, 0) - base["flows"].get(k, 0) == D(a)
            for k, a in actual["cash_flow_deltas_usd"].items()
        )
        pos = {
            n: {"p5": base["positions"].get(n, 0), "p15": cand["positions"].get(n, 0)}
            for n in set(base["positions"]) | set(cand["positions"])
            if base["positions"].get(n, 0) != cand["positions"].get(n, 0)
        }
        assert pos == {n: dmap(r) for n, r in actual["changed_positions"].items()}
        diffs[str(day)] = {**delta, "nav_usd": sum(delta.values()), "changed_positions": len(pos)}
    return {
        "protocol_sha256": out["protocol_sha256"],
        "result_sha256": digest(stage / "result.json"),
        "daily_rows_per_book": len(days),
        "changed_second_order_rows": len(expected_changes),
        "risk_states_per_book": {"design": 4, "independent": 5},
        "second_policy_target_cap": ".20",
        "books": books_report,
        "differences": diffs,
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = json.dumps(main(args.stage), indent=2, ensure_ascii=False, default=str) + "\n"
    if args.check:
        assert text == Path(__file__).with_name("independent_result.json").read_text()
        print(sha256(text.encode()).hexdigest())
    else:
        print(text, end="")
