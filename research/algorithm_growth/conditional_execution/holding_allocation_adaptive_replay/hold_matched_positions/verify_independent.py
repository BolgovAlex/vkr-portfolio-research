"""Independent P31 Decimal ledger through the first unsupported right."""

import argparse
import json
from datetime import date
from decimal import Decimal as D
from decimal import getcontext
from hashlib import sha256
from pathlib import Path

import pandas as pd

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
    run as p19,
)

HERE = Path(__file__).resolve().parent
PROTOCOL = "809fe9c60187e4811ef42d0ef773fec54533c2b0b81feb8504b25dc550ea2437"
RUN = "4c8ef77d6f0b5bc7167861f7e03de39d61105a05fa8e111b8f9368fdce1f5b33"
RESULT = "8fcb30834f320f4dc07d04095b651e5c5a26592caef05006a452e13e91676dee"
FIELDS = (
    "settled_cash_usd",
    "unsettled_sales_usd",
    "dividend_receivables_usd",
    "marked_positions_usd",
)
getcontext().prec = 50


def run_check():
    assert sha256((HERE / "run.py").read_bytes()).hexdigest() == RUN
    pr = (HERE / "protocol.json").read_bytes()
    assert sha256(pr).hexdigest() == PROTOCOL
    protocol = json.loads(pr)
    rr = (HERE / "result.json").read_bytes()
    assert sha256(rr).hexdigest() == RESULT
    result = json.loads(rr)
    assert (
        result["status"] == "blocked_input"
        and result["candidate_positive_at_terminal"] is None
    )
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    previous = json.loads(
        (HERE.parent / "matched_budget_replay/result.json").read_bytes()
    )
    p22 = json.loads((HERE.parent / "exact_replay/result.json").read_bytes())
    parent, accepted, pairs = p19.load_protocol()
    tape, *_ = p19.inputs(parent, accepted, pairs)
    marks, events = tape[:2]
    sessions = pd.read_csv(Path.cwd() / "data/release_v1/market_inputs/sessions.csv")[
        "session_date"
    ].tolist()
    idx = sessions.index("2021-04-01")
    days = sessions[idx : idx + 5]
    assert days == [
        "2021-04-01",
        "2021-04-05",
        "2021-04-06",
        "2021-04-07",
        "2021-04-08",
    ]
    mapping = {
        "candidate": (previous["replay"], "group_repeat"),
        "matched_control": (previous["replay"], "group_first"),
        "original_second": (p22, "group_first"),
    }
    reconstructed = {}
    out = {
        "result_sha256": RESULT,
        "protocol_sha256": PROTOCOL,
        "status": "blocked_input",
        "last_common_date": "2021-04-07",
        "branches": {},
        "contrasts": {},
        "scope": "absolute NAV not known from 2021-04-08; no event corrections or post-stop extrapolation",
    }
    for name, (source, arm) in mapping.items():
        book = source["books"][arm]
        point = book["checkpoints"]["2021-04-01"]
        positions = {k: D(v) for k, v in point["positions"].items()}
        cash = D(point["settled_cash_usd"])
        pending = {
            d: sum((D(r["net_sale_receivable_usd"]) for r in rows), D(0))
            for d, rows in book["sale_proceeds_by_release"].items()
            if d > "2021-04-01"
        }
        claims = {
            (r["security_id"], r["ex_date"], r["payable_on"]): D(r["receivable_usd"])
            for r in source["ending_dividend_claims"][arm]
        }
        assert len(claims) == len(source["ending_dividend_claims"][arm])
        assert sum(pending.values(), D(0)) == D(point["unsettled_sales_usd"]) and sum(
            claims.values(), D(0)
        ) == D(point["dividend_receivables_usd"])
        observations = []
        flow = []
        peak = D(0)
        maxdd = D(0)
        for day in days:
            d = date.fromisoformat(day)
            if day > "2021-04-01":
                for sym, event in sorted(events.get(d, {}).items()):
                    if sym not in positions:
                        continue
                    if event.cash_failure or event.basis_failure:
                        reason = event.event_status
                    elif event.event_type == "dividends" and (
                        pd.isna(event.payable_on)
                        or event.event_status
                        not in (
                            "cash_amount_and_payable_supported",
                            "confirmed_nominal_cash_from_issuer",
                        )
                    ):
                        reason = "unsupported_dividend_or_missing_payable"
                    else:
                        assert (
                            event.event_type == "dividends"
                            and D(str(event.split_ratio)) == 1
                            and not pd.isna(event.payable_on)
                        )
                        key = (sym, day, str(event.payable_on.date()))
                        assert key not in claims
                        claims[key] = positions[sym] * D(str(event.cash_usd))
                        flow.append((day, "dividend", claims[key]))
                        continue
                    stop = result["stops"][name]
                    assert (day, sym, str(positions[sym]), reason) == (
                        stop["date"],
                        stop["security_id"],
                        stop["held_lots"],
                        stop["reason"],
                    )
                    assert (day, sym) == ("2021-04-08", "CUSIP.00206R102")
                    out["branches"][name] = {
                        "stop": stop,
                        "raw_event": {
                            "type": event.event_type,
                            "status": event.event_status,
                            "cash_failure": bool(event.cash_failure),
                            "basis_failure": bool(event.basis_failure),
                            "cash_usd": str(event.cash_usd),
                            "payable_on": str(event.payable_on),
                            "split_ratio": str(event.split_ratio),
                        },
                    }
                    break
                else:
                    for release in sorted(pending):
                        if release <= day:
                            amount = pending.pop(release)
                            cash += amount
                            flow.append((day, "sale_release", amount))
                    paid = [k for k in claims if k[2] <= day]
                    if paid:
                        amount = sum((claims.pop(k) for k in paid), D(0))
                        cash += amount
                        flow.append((day, "dividend_payment", amount))
                if name in out["branches"]:
                    break
            marked = sum(
                (
                    qty * D(str(marks.at[(day, sym), "nominal_close_candidate_usd"]))
                    for sym, qty in positions.items()
                ),
                D(0),
            )
            unsettled = sum(pending.values(), D(0))
            receivable = sum(claims.values(), D(0))
            nav = cash + unsettled + receivable + marked
            peak = max(peak, nav)
            maxdd = max(maxdd, 1 - nav / peak)
            row = result["daily"][name][len(observations)]
            assert row["date"] == day
            assert (nav, cash, unsettled, receivable, marked) == tuple(
                D(row[k]) for k in ("nav_usd", *FIELDS)
            )
            assert positions == {k: D(v) for k, v in row["positions"].items()}
            expected_claims = {
                (r["security_id"], str(r["ex_date"]), str(r["payable_on"])): D(
                    r["receivable_usd"]
                )
                for r in row["open_claims"]
            }
            assert claims == expected_claims
            assert pending == {
                d: sum((D(r["net_sale_receivable_usd"]) for r in rows), D(0))
                for d, rows in row["unsettled_sales"].items()
            }
            observations.append((day, nav, cash, unsettled, receivable, marked))
        assert len(observations) == len(result["daily"][name]) == 4
        recorded = [
            (r["date"], r["type"], D(r["amount_usd"]))
            for r in result["cash_and_corporate_actions"][name]
        ]
        assert flow == recorded and flow == [
            ("2021-04-06", "dividend_payment", D(".6185")),
            ("2021-04-07", "sale_release", D("230.540817")),
            ("2021-04-07", "dividend_payment", D(".4338")),
        ]
        assert abs(
            maxdd - D(result["maximum_observed_drawdown_since_initial"][name])
        ) < D("1e-38")
        last = observations[-1]
        out["branches"][name].update(
            {
                "last_nav_usd": str(last[1]),
                "cash_usd": str(last[2]),
                "pending_sales_usd": str(last[3]),
                "claims_usd": str(last[4]),
                "marked_usd": str(last[5]),
                "flows": [(a, b, str(c)) for a, b, c in flow],
            }
        )
        reconstructed[name] = observations
    for left, right in [
        ("candidate", "matched_control"),
        ("candidate", "original_second"),
        ("matched_control", "original_second"),
    ]:
        name = left + "_minus_" + right
        a0, a1 = reconstructed[left][0], reconstructed[left][-1]
        b0, b1 = reconstructed[right][0], reconstructed[right][-1]
        initial = a0[1] - b0[1]
        last = a1[1] - b1[1]
        components = {
            k: a1[i] - b1[i] for i, k in zip((2, 3, 4, 5), FIELDS, strict=True)
        }
        changes = {
            k: components[k] - (a0[i] - b0[i])
            for i, k in zip((2, 3, 4, 5), FIELDS, strict=True)
        }
        expected = result["contrasts"][name]
        assert (initial, last, last - initial) == tuple(
            D(expected[k])
            for k in (
                "initial_nav_delta_usd",
                "last_common_nav_delta_usd",
                "delta_change_after_initial_usd",
            )
        )
        assert components == {
            k: D(v) for k, v in expected["component_deltas_usd"].items()
        } and changes == {
            k: D(v) for k, v in expected["component_changes_after_initial_usd"].items()
        }
        assert (
            sum(components.values(), D(0)) == last
            and sum(changes.values(), D(0)) == last - initial
        )
        out["contrasts"][name] = {
            "initial_usd": str(initial),
            "last_usd": str(last),
            "changes_usd": {k: str(v) for k, v in changes.items()},
        }
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = run_check()
    payload = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P31 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


if __name__ == "__main__":
    main()
