"""Independent original-tape Decimal ledger accepting supported issuer cash status."""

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
PROTOCOL = "89d3a28bbf4d2c9b4677504d497d6934fa5b8956e7be88ac1bc68a8c0a6fcf1f"
RUN = "08a82edc913b1f3cb0c395f6dd25705c812b6ef2185915ddd31ecd2032c202c7"
RESULT = "e6f4333e0d179b257588216f9a947e54203395d261a1aec1f6d1f0aba25d22f5"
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
        result["status"] == "complete"
        and not result["stops"]
        and result["common_prefix_end"] == "2021-04-30"
    )
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    for path, digest in protocol["workspace_sha256"].items():
        assert sha256((p19.ROOT / path).read_bytes()).hexdigest() == digest
    p31 = json.loads((HERE.parent / "hold_matched_positions/result.json").read_bytes())
    p31protocol = json.loads(
        (HERE.parent / "hold_matched_positions/protocol.json").read_bytes()
    )
    for path, digest in p31protocol["inputs_sha256"].items():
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
    i = sessions.index("2021-04-01")
    j = sessions.index("2021-04-30")
    days = sessions[i : j + 1]
    assert len(days) == 21
    event = events[date(2021, 4, 8)]["CUSIP.00206R102"]
    assert (
        event.event_type == "dividends"
        and event.event_status == protocol["source_status"]
        and not event.cash_failure
        and not event.basis_failure
    )
    assert (
        D(str(event.cash_usd)) == D(".52")
        and str(event.payable_on.date()) == "2021-05-03"
        and D(str(event.split_ratio)) == 1
    )
    mapping = {
        "candidate": (previous["replay"], "group_repeat"),
        "matched_control": (previous["replay"], "group_first"),
        "original_second": (p22, "group_first"),
    }
    out = {
        "result_sha256": RESULT,
        "protocol_sha256": PROTOCOL,
        "status": "complete",
        "branches": {},
        "contrasts": {},
        "scope": "conditional fixed positions, original event values and prices, not adaptive annual strategy risk",
    }
    reconstructed = {}
    for name, (source, arm) in mapping.items():
        book = source["books"][arm]
        point = book["checkpoints"]["2021-04-01"]
        positions = {k: D(v) for k, v in point["positions"].items()}
        cash = D(point["settled_cash_usd"])
        assert positions["CUSIP.00206R102"] == 1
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
                # These are the source statuses; no source event is mutated
                for sym, e in sorted(events.get(d, {}).items()):
                    if sym not in positions:
                        continue
                    assert (
                        not e.cash_failure
                        and not e.basis_failure
                        and e.event_type == "dividends"
                        and D(str(e.split_ratio)) == 1
                    )
                    assert e.event_status in (
                        "cash_amount_and_payable_supported",
                        "confirmed_nominal_cash_from_issuer",
                        "primary_cash_and_cta_supported_price_basis",
                    )
                    value = D(str(e.cash_usd))
                    assert (
                        value.is_finite()
                        and value > 0
                        and not pd.isna(e.payable_on)
                        and e.payable_on.date() >= d
                    )
                    key = (sym, day, str(e.payable_on.date()))
                    assert key not in claims
                    claims[key] = positions[sym] * value
                    flow.append((day, "dividend", sym, claims[key]))
                for release in sorted(pending):
                    if release <= day:
                        amount = pending.pop(release)
                        cash += amount
                        flow.append((day, "sale_release", None, amount))
                paid = [k for k in claims if k[2] <= day]
                if paid:
                    amount = sum((claims.pop(k) for k in paid), D(0))
                    cash += amount
                    flow.append((day, "dividend_payment", None, amount))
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
            assert claims == {
                (r["security_id"], str(r["ex_date"]), str(r["payable_on"])): D(
                    r["receivable_usd"]
                )
                for r in row["open_claims"]
            }
            assert pending == {
                k: sum((D(r["net_sale_receivable_usd"]) for r in rows), D(0))
                for k, rows in row["unsettled_sales"].items()
            }
            observations.append((day, nav, cash, unsettled, receivable, marked))
        assert len(observations) == len(result["daily"][name]) == 21
        assert result["daily"][name][:4] == p31["daily"][name]
        recorded = [
            (
                r["date"],
                r["type"],
                r.get("security_id"),
                D(r["receivable_usd"] if r["type"] == "dividend" else r["amount_usd"]),
            )
            for r in result["cash_and_corporate_actions"][name]
        ]
        assert (
            flow == recorded
            and result["cash_and_corporate_actions"][name][:3]
            == p31["cash_and_corporate_actions"][name]
        )
        assert (
            sum(
                1
                for d, typ, sym, value in flow
                if (d, typ, sym, value)
                == ("2021-04-08", "dividend", "CUSIP.00206R102", D(".52"))
            )
            == 1
        )
        assert claims["CUSIP.00206R102", "2021-04-08", "2021-05-03"] == D(".52")
        assert abs(
            maxdd - D(result["maximum_observed_drawdown_since_initial"][name])
        ) < D("1e-38")
        last = observations[-1]
        out["branches"][name] = {
            "last_nav_usd": str(last[1]),
            "cash_usd": str(last[2]),
            "pending_sales_usd": str(last[3]),
            "claims_usd": str(last[4]),
            "marked_usd": str(last[5]),
            "max_drawdown": str(maxdd),
            "att_receivable_usd": ".52",
            "att_payable_on": "2021-05-03",
            "flows": len(flow),
        }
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
            "components_usd": {k: str(v) for k, v in components.items()},
            "changes_usd": {k: str(v) for k, v in changes.items()},
        }
    assert result["candidate_positive_at_terminal"] == (
        D(out["contrasts"]["candidate_minus_matched_control"]["last_usd"]) > 0
    )
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    out = run_check()
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P31a receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


if __name__ == "__main__":
    main()
