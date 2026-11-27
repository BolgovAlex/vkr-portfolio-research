"""Repeat the frozen nominal event fixture with a deterministic instrument."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from tools.s08 import verify


def replay_event():
    settings = verify.load_json(verify.CONFIG)
    checks = verify.load_json(verify.PROTOCOL)
    context, sources = verify.origin_inputs(settings["origin"])
    keys = context["keys"]
    initial, *details = verify.trade_plan(np.zeros(len(keys)), context["caps"][0], context, first=True)
    tied = np.flatnonzero(initial.max() - initial <= 1e-12)
    selected = min(tied, key=keys.__getitem__)
    original_argmax = int(np.argmax(initial))

    factors, _ = verify.make_factors(context, settings["horizon_sessions"], settings["decision_step_sessions"],
                                     checks["path_index"] + 1, checks["draw_seed"])
    sample = factors[checks["path_index"]]
    fraction = checks["event_replay_fraction"]

    # Подмена действует только при выборе бумаги для искусственного события
    selector = np.zeros_like(initial)
    selector[selected] = initial[selected]
    with patch.object(verify, "trade_plan", return_value=(selector, *details)) as fixture_selector:
        nav, decisions, events = verify.nominal_replay(sample, context, settings, checks, fraction, event_mode=True)
    assert fixture_selector.call_count == 1
    paired, paired_decisions, _ = verify.nominal_replay(sample, context, settings, checks, fraction, event_mode=True)
    baseline, _, no_events = verify.nominal_replay(sample, context, settings, checks, fraction)
    assert len(nav) == len(paired) == len(baseline) == settings["horizon_sessions"] + 1
    assert len(events) == 3 and not no_events
    assert [row["reason"] for row in decisions] == [row["reason"] for row in paired_decisions]
    return {
        "inputs": sources,
        "tied_instruments": [keys[i] for i in tied],
        "control_instrument": keys[selected],
        "unrounded_argmax_instrument": keys[original_argmax],
        "daily_marks": len(nav),
        "decision_count": len(decisions),
        "events": events,
        "terminal_nav_usd": float(nav[-1]),
        "unrounded_argmax_terminal_nav_usd": float(paired[-1]),
        "paired_no_event_terminal_nav_usd": float(baseline[-1]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archived_ledger", type=Path)
    args = parser.parse_args()
    expected = json.loads(args.archived_ledger.read_bytes())["event_path"]
    with threadpool_limits(1):
        result = replay_event()
    delta = abs(result["terminal_nav_usd"] - expected["terminal_nav"])
    assert delta <= 1e-8
    assert abs(result["paired_no_event_terminal_nav_usd"] - expected["paired_no_event_nav"]) <= 1e-8
    assert [(event["event"], event["session"], event["claim"]) for event in result["events"]] == [
        (event["event"], event["session"], event["claim"]) for event in expected["events"]
    ]
    result["absolute_difference_from_archived_usd"] = delta
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
