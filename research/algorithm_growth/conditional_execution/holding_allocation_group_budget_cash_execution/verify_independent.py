"""Сверить P16 по исходным лимитам, котировкам и первичной ленте на одном закрытии"""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import Decimal as D, ROUND_FLOOR
from hashlib import sha256
import json
from pathlib import Path
import numpy as np
import pandas as pd
import replay as annual


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def lots_digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def book_from_tape(orders, metadata, starting, fee):
    rows = {}
    for name, q in orders.items():
        mark, limit, close = metadata[name]
        filled = q if close <= limit else 0
        gross = filled * close
        rows[name] = dict(
            q=q,
            filled=filled,
            rejected=q - filled,
            mark=mark,
            limit=limit,
            px=close,
            gross=gross,
            fee=gross * fee,
        )
    total = lambda key: sum((v[key] for v in rows.values()), D(0))
    gross = total("gross")
    fees = total("fee")
    positions = {n: r["filled"] for n, r in rows.items() if r["filled"]}
    cash = starting - gross - fees
    return rows, dict(
        orders=len(orders),
        filled_names=len(positions),
        filled_lots=total("filled"),
        refused_names=len(rows) - len(positions),
        refused_lots=total("rejected"),
        submitted_lots=total("q"),
        positions=positions,
        signal_marked=sum(v["mark"] * v["q"] for v in rows.values()),
        planned_reserve=sum(v["limit"] * v["q"] * (1 + fee) for v in rows.values()),
        gross=gross,
        fees=fees,
        cash=cash,
        nav=cash + gross,
    )


def compare_book(b, rows, a, signal, close):
    statuses = Counter("filled" if v["filled"] else "outside_presubmitted_limit" for v in rows.values())
    record = b["execution"][signal]
    assert record["status_counts"] == dict(statuses) and record["scheduled_close"] == close
    entries = {r["security_id"]: r for r in record["orders"]}
    assert set(entries) == set(rows) and len(entries) == len(record["orders"])
    for n, v in rows.items():
        report = entries[n]
        assert report["native_trade_access"] and not report["source_halt"]
        assert (
            D(report["lots"]) == v["q"]
            and D(report["modeled_close_usd"]) == v["px"]
            and D(report["limit_usd"]) == v["limit"]
        )
        if v["filled"]:
            assert report["status"] == "filled" and D(report["fee_usd"]) == v["fee"]
        else:
            assert report["status"] == "outside_presubmitted_limit" and report["fee_usd"] is None
    fills = [(date, n, D(q), D(px), D(f)) for date, n, q, px, f in b["fills"]]
    assert sorted(fills) == sorted(
        (close, n, D(v["q"]), v["px"], v["fee"]) for n, v in rows.items() if v["filled"]
    )
    assert b["dated_rights"] == [] and b["sale_proceeds_by_release"] == {}
    assert [x["date"] for x in b["daily"]] == [signal, close] and set(b["checkpoints"]) == {signal, close}
    assert b["checkpoints"][signal]["positions"] == {}
    assert {n: D(q) for n, q in b["checkpoints"][close]["positions"].items()} == a["positions"]
    assert all(
        D(b["daily"][-1][k]) == v
        for k, v in [
            ("settled_cash_usd", a["cash"]),
            ("marked_positions_usd", a["gross"]),
            ("nav_usd", a["nav"]),
            ("dividend_receivables_usd", 0),
            ("unsettled_sales_usd", 0),
        ]
    )
    accounting = b["accounting"]
    assert accounting["independent_daily_nav_marks"] == 2 and accounting["independent_signal_batches"] == 1
    assert accounting["independent_fills"] == len(fills) and D(accounting["maximum_nav_error_usd"]) == 0
    assert D(accounting["traded_notional_usd"]) == a["gross"] and D(accounting["fees_usd"]) == a["fees"]
    assert D(accounting["gross_distributions_usd"]) == D(accounting["ending_receivables_usd"]) == 0


def main(stage):
    h = stage.parent
    p = load(stage / "protocol.json")
    out = load(stage / "result.json")
    assert digest(stage / "result.json") == "c2acc6a9a73922d81789bcafb7ea66654d129ce7c8e1916321341bc1754f6bff"
    case = p["case"]
    d = {
        "p4": "holding_allocation_cash_prefix",
        "p5": "holding_allocation_lot_budget",
        "p8": "holding_allocation_budget_execution",
        "p14": "holding_allocation_group_budget_cash_feasibility",
        "p15": "holding_allocation_group_budget_cash_trial",
    }
    assert (
        digest(stage / "protocol.json")
        == out["protocol_sha256"]
        == "54f4f245db7aa8f4f8cbd7a1927569a5729249aa0ffa17b9cac2ff2d7a8bd2aa"
    )
    for k, v in p.items():
        if not k.endswith("_sha256") or "lots" in k:
            continue
        idx, item, _ = k.split("_")
        path = h / d[idx] / ("run.py" if item == "runner" else item + ".json")
        assert digest(path) == v, k
    p4, p5, p8, p14, p15 = (load(h / d[k] / "result.json") for k in ("p4", "p5", "p8", "p14", "p15"))
    sel = load(h / d["p15"] / "selection.json")
    datestr, execstr = case["signal"], case["execution"]
    sig, exe = date.fromisoformat(datestr), date.fromisoformat(execstr)
    fee = D(case["fee_bps"]) / 10000
    start = D(case["starting_nav_and_settled_cash_usd"])
    spec = load(Path("research/stages/s06/scenarios/protocol.json"))
    tape, *_ = annual.native_inputs(sig, date(2021, 12, 31), spec)
    marks, events, signals, clock, _, _, halts, active, _, _ = tape
    benchmark = (
        pd.read_csv(Path(load(annual.HERE / "price_protocol.json")["benchmark"]), parse_dates=["date"])
        .set_index("date")
        .adjusted_close
    )
    levels = load(annual.HERE / "calibration.json")["regimes"][case["regime"]]["levels"]
    assert levels[0] == 1 and list(clock)[:2] == [sig, exe] and execstr == case["last_mark"]
    scale = levels[1] / (float(benchmark.loc[pd.Timestamp(exe)]) / float(benchmark.loc[pd.Timestamp(sig)]))
    signal = signals[sig].set_index("security_id")["close_nominal_candidate_usd"]
    src = p5["rounding"]["orders"]
    books = {
        "p5": {r["security_id"]: r["budget_lots"] for r in src if r["budget_lots"]},
        "p15": sel["positive_lots"],
    }
    metadata = {}
    for r in src:
        n = r["security_id"]
        px = D(
            str(float(np.round(marks.at[(pd.Timestamp(exe), n), "nominal_close_candidate_usd"] * scale, 2)))
        )
        m = D(str(signal[n]))
        lim = (m * D("1.05")).quantize(D(".01"), rounding=ROUND_FLOOR)
        assert m == D(r["signal_mark_usd"]) and lim == D(r["limit_usd"])
        assert (exe, n) in active and (exe, n) not in halts
        event = events.get(exe, {}).get(n)
        assert event is None or (
            not event.basis_failure and not event.cash_failure and event.split_ratio == 1
        )
        metadata[n] = m, lim, px
    rows = {}
    accounts = {}
    for tag, orders in books.items():
        assert len(orders) == case[tag + "_order_count"] and lots_digest(orders) == p[tag + "_lots_sha256"]
        for g, group in p14["groups"].items():
            assert sum(
                orders.get(r["security_id"], 0) * metadata[r["security_id"]][0] for r in group["orders"]
            ) == D(case["group_budgets_usd"][g])
            assert all(orders.get(r["security_id"], 0) <= r["global_cap"] for r in group["orders"])
        rows[tag], accounts[tag] = book_from_tape(orders, metadata, start, fee)
        a = accounts[tag]
        assert a["signal_marked"] == D(case["marked_budget_usd"]) and a["planned_reserve"] == D(
            case["reserved_usd"]
        )
        assert {n: (D(q), D(l)) for n, q, l in out["source_batches"][tag]["orders"]} == {
            n: (D(q), metadata[n][1]) for n, q in orders.items()
        }
        compare_book(out["books"][tag], rows[tag], a, datestr, execstr)
        summary = out["summary"][tag]
        fields = {
            "processed_orders": "orders",
            "filled_orders": "filled_names",
            "refused_orders": "refused_names",
            "submitted_lots": "submitted_lots",
            "filled_lots": "filled_lots",
            "refused_lots": "refused_lots",
            "signal_marked_usd": "signal_marked",
            "limit_cash_reserve_usd": "planned_reserve",
            "gross_execution_usd": "gross",
            "fees_usd": "fees",
        }
        for field, calculated in fields.items():
            assert D(summary[field]) == a[calculated], (tag, field)
        assert D(summary["cash_outflow_usd"]) == a["gross"] + a["fees"]
    assert out["books"]["p5"] == p8["books"]["budget"] and out["summary"]["p5"] == p8["summary"]["budget"]
    assert out["p5_matches_p8_budget_book"] and out["status"] == "complete"
    assert sel["protocol_sha256"] == p["p15_protocol_sha256"] and p15["evaluation"]["passes_all_masks"]
    assert out["scenario"] == p4["scenarios"][datestr] == p8["scenario"]
    names = sorted(set(books["p5"]) | set(books["p15"]))
    contributions = {}
    for n in names:
        q0 = books["p5"].get(n, 0)
        q1 = books["p15"].get(n, 0)
        m, lim, px = metadata[n]
        changed = q1 - q0
        fills = changed if px <= lim else 0
        refusal = changed - fills
        contributions[n] = dict(
            submitted=changed,
            filled=fills,
            refused=refusal,
            planned_mark=changed * m,
            filled_mark=fills * m,
            refused_mark=refusal * m,
            gross=px * fills,
            fees=fee * px * fills,
        )
    delta = {k: sum(row[k] for row in contributions.values()) for k in next(iter(contributions.values()))}
    a0 = accounts["p5"]
    a1 = accounts["p15"]
    assert delta["planned_mark"] == delta["filled_mark"] + delta["refused_mark"] == 0
    assert delta["gross"] == a1["gross"] - a0["gross"] and delta["fees"] == a1["fees"] - a0["fees"]
    assert a1["cash"] - a0["cash"] == -delta["gross"] - delta["fees"]
    assert a1["nav"] - a0["nav"] == (a1["cash"] - a0["cash"]) + delta["gross"] == -delta["fees"]
    comp = out["comparison"]
    assert comp["direction"] == "p15_minus_p5" and not comp["source_price_missing_names"]
    changed = {x["security_id"]: x for x in comp["different_names"]}
    assert set(changed) == {n for n, r in contributions.items() if r["submitted"]}
    for n, r in changed.items():
        part = contributions[n]
        for tag in books:
            row = rows[tag].get(n)
            if row is None:
                assert r[tag] is None and D(r[tag + "_executed_lots"]) == 0
            else:
                assert D(r[tag + "_executed_lots"]) == row["filled"]
                assert D(r[tag]["lots"]) == row["q"] and D(r[tag]["modeled_close_usd"]) == row["px"]
                assert r[tag]["status"] == ("filled" if row["filled"] else "outside_presubmitted_limit")
        assert D(r["executed_lots_delta"]) == part["filled"]
        assert D(r["gross_delta_usd"]) == part["gross"] and D(r["fee_delta_usd"]) == part["fees"]
    assert D(comp["gross_buys_delta_usd"]) == delta["gross"] and D(comp["fees_delta_usd"]) == delta["fees"]
    assert D(comp["paid_dividends_delta_usd"]) == 0 and D(comp["nav_delta_usd"]) == a1["nav"] - a0["nav"]
    verified_components = {
        "settled_cash_usd": a1["cash"] - a0["cash"],
        "marked_positions_usd": delta["gross"],
        "unsettled_sales_usd": D(0),
        "dividend_receivables_usd": D(0),
    }
    assert verified_components == {n: D(v) for n, v in comp["nav_components_delta_usd"].items()}
    return {
        "p15_protocol_sha256": p["p15_protocol_sha256"],
        "protocol_sha256": digest(stage / "protocol.json"),
        "result_sha256": digest(stage / "result.json"),
        "p5_identical_to_p8": True,
        "summary": {t: {k: v for k, v in a.items() if k != "positions"} for t, a in accounts.items()},
        "names_in_union": len(names),
        "changed_names": sum(x["submitted"] != 0 for x in contributions.values()),
        "signed_lot_contributions": {n: r for n, r in contributions.items() if r["submitted"] != 0},
        "delta_p15_minus_p5": {
            **delta,
            "closing_cash": a1["cash"] - a0["cash"],
            "closing_nav": a1["nav"] - a0["nav"],
        },
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = json.dumps(main(args.stage), ensure_ascii=False, indent=2, default=str) + "\n"
    if args.check:
        assert text == Path(__file__).with_name("independent_result.json").read_text()
        print(sha256(text.encode()).hexdigest())
    else:
        print(text, end="")
