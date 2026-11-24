"""Replay only the dynamic 16.5% target ceiling on the nominal S09 2020 inputs."""

import argparse
import json
from datetime import date
from math import isclose
from pathlib import Path

import pandas as pd

from tools.s09 import broad_annual_risk as annual
from tools.s09 import dynamic_cushion_stocks as base
from tools.s09 import fortive_vontier_replay as vontier
from tools.s09 import pvh_date_sensitivity as pvh
from tools.s09 import stock_spin_off_ledger as spin
from tools.stage_close.s03 import ROOT, file_info, load_json

SCOPE = "issuer_record_nyse_rule"
MODE = "confirmed_volume"
PROTOCOL = base.OUT / "annual_risk" / "protocol.json"
RESULT = vontier.OUT / "ceiling_2020.json"
LAGS = (1, 3)
DELTA_FIELDS = (
    "last_nav_usd", "net_of_paid_loss_usd", "goal_shortfall_usd",
    "max_flow_adjusted_drawdown_pct", "maximum_common_close_loss_usd",
    "paid_on_time_usd", "fees_usd", "turnover_usd",
)


def verify_published(reference, replayed):
    assert reference.keys() == replayed.keys()
    for field, value in reference.items():
        actual = replayed[field]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            assert isinstance(actual, (int, float)) and isclose(actual, value, rel_tol=1e-12, abs_tol=1e-8), (
                field, actual, value
            )
        else:
            assert actual == value, (field, actual, value)


def market_inputs():
    market, rule, _, _ = pvh.load_fortive()
    previous = load_json(pvh.OUT)
    recorded = load_json(vontier.RESULT)
    assert file_info(pvh.OUT) == recorded["prior_experiment"]
    for receipt in [*previous["inputs"], *previous["code"], *recorded["inputs"], *recorded["code"]]:
        assert file_info(ROOT / receipt["path"]) == receipt

    dates = tuple(day for day in market.dates if day >= vontier.EVENT)
    parent_marks = vontier.fortive_nominal_marks(dates)
    child_marks = vontier.vontier_nominal_marks(dates)
    consensus = pd.read_csv(pvh.CONSENSUS, dtype=str)
    quarantine = pd.read_csv(pvh.QUARANTINE, dtype=str)
    case, ccl_marks = vontier.october_market(market, pvh.RULE_DATE)
    before = previous["cases"][SCOPE + "_with_ccl_valuation_and_october_events"]["results"]
    expected = {(row["execution"], row["lag"], row["policy"]): row for row in before}
    october = vontier.baseline_traces(case, ccl_marks, {**rule, "execution_modes": [MODE]}, expected)

    market = vontier.add_separation(case, parent_marks, child_marks)
    market = vontier.cash_overlay(market, "LEN", vontier.LEN, vontier.LEN_DIVIDEND, date(2020, 10, 30),
                                  0.25, vontier.LEN_NOTICE, consensus)
    market = vontier.add_split(market, "NEE", vontier.NEE, "US.CIK0000753308.COMMON",
                               vontier.NEE_SPLIT, 4., 75.78, vontier.NEE_NOTICE)
    market = vontier.add_holding_marks(market)
    market = vontier.cash_overlay(market, "O", vontier.REALTY, vontier.REALTY_DIVIDEND, date(2020, 11, 13),
                                  0.234, vontier.REALTY_NOTICE, consensus)
    market = vontier.cash_overlay(market, "ROL", vontier.ROL, vontier.ROL_DIVIDEND, date(2020, 12, 10),
                                  0.21, vontier.ROL_NOTICE, quarantine)
    market = vontier.cash_overlay(market, "FTV", vontier.FTV, vontier.FTV_DIVIDEND, date(2020, 12, 28),
                                  0.07, vontier.FTV_NOTICE, consensus)
    market = vontier.with_pfizer_distribution(market)
    market = vontier.cash_overlay(market, "NEE", vontier.NEE, date(2020, 11, 25), date(2020, 12, 15),
                                  0.35, vontier.NEE_CASH_NOTICE, consensus)
    market = vontier.cash_overlay(market, "DD", vontier.DD, date(2020, 11, 27), date(2020, 12, 15),
                                  0.30, vontier.DD_CASH_NOTICE, consensus)
    market = vontier.add_split(market, "ROL", vontier.ROL, "US.CIK0000084839.COMMON", vontier.ROL_SPLIT,
                               1.5, 36.67, vontier.ROL_NOTICE + " | " + vontier.ROL_OCC)
    market = vontier.resolve_year_end_events(market, consensus)
    return market, rule, ccl_marks, october, recorded


def replay_ablation():
    settings = load_json(PROTOCOL)
    market, rule, ccl_marks, october, recorded = market_inputs()
    ceiling = float(settings["stress_variant"]["equity_ceiling"])
    capped_rule = annual.method_rule(rule, settings, "dynamic_ceiling")
    assert {key for key in capped_rule if capped_rule[key] != rule[key]} == {"equity_max_multiplier"}
    stored = {(row["lag"], row["policy"]): row for row in recorded["cases"][SCOPE]
              if row["execution"] == MODE and row["lag"] in LAGS}
    comparisons = []
    with vontier.without_ccl_execution(ccl_marks):
        for lag in LAGS:
            originals = vontier.run_pair(market, rule, MODE, lag, october[MODE, lag])
            for row in originals:
                verify_published(stored[lag, row["policy"]], row)

            trace = spin.replay(market, capped_rule, "all_fractional", lag, MODE, True)
            daily, _, fills, _, blocked = trace
            assert all((when, key) not in market.valuation_only for _, when, key, *_ in fills)
            error = spin.reconcile(market, capped_rule, lag, MODE, trace)
            summary = base.summarize(trace, len(daily), "all_fractional", MODE, lag, True, capped_rule, error)
            summary.update({
                "policy": "dynamic_ceiling",
                "maximum_target_equity_fraction": float(daily.equity_fraction.max()),
                "maximum_common_close_loss_usd": float((rule["initial_usd"] - daily.nav - daily.paid).max()),
                "matched_original_end": all(row["paired_end"] == summary["paired_end"] for row in originals),
                "vnt_fractional_units": sum(quantity for _, when, key, quantity, *_ in fills
                                            if when < vontier.EVENT and key == vontier.FTV) * 0.4,
                "vtrs_entitlement_units": sum(quantity for _, when, key, quantity, *_ in fills
                                              if when < vontier.PFIZER_EX_DATE and key == vontier.PFE) * 0.124079,
                "last_cash_in_lieu_reference_mark_usd": float(daily.spin_off_cash_in_lieu_mark_usd.iloc[-1]),
                "last_locked_child_mark_usd": float(daily.spin_off_undelivered_equity_mark_usd.iloc[-1]),
            })
            assert summary["maximum_target_equity_fraction"] <= ceiling + 1e-12
            assert (summary["stop"] is None) == (blocked is None)
            reference = next(row for row in originals if row["policy"] == "dynamic")
            delta = ({key: summary[key] - reference[key] for key in DELTA_FIELDS}
                     if summary["matched_original_end"] else None)
            comparisons.append({
                "lag": lag, "baseline": originals, "capped": summary,
                "capped_minus_dynamic_at_common_end": delta,
            })
    return {
        "scope": "S09 historical nominal 2020 at conditional Close, PVH issuer record convention, confirmed volume",
        "ceiling": ceiling, "ceiling_field_changed": "equity_max_multiplier",
        "uncertain_corporate_action_treatment": recorded["scope"],
        "input_protocol": file_info(PROTOCOL), "historical_reference": file_info(vontier.RESULT),
        "four_published_baselines_matched": True, "comparisons": comparisons,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RESULT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = replay_ablation()
    if args.check:
        assert result == json.loads(args.output.read_text(encoding="utf-8"))
        print("PASS deterministic repeat")
    else:
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for row in result["comparisons"]:
        changed = row["capped"]
        print(f"lag={row['lag']}: {changed['paired_end']} stop={changed['stop']}; "
              f"loss={changed['net_of_paid_loss_usd']:.2f}, shortfall={changed['goal_shortfall_usd']:.2f}, "
              f"drawdown={changed['max_flow_adjusted_drawdown_pct']:.4f}%, paid={changed['paid_on_time_usd']:.2f}")


if __name__ == "__main__":
    main()
