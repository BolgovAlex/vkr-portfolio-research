"""Авторские проверки изоляции и пересечений ценовых фаз"""

import csv
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from phase_audit import phase_audit


S0, E0 = "2020-01-02", "2020-01-03"
S1, E1, END = E0, "2020-01-06", "2020-01-07"
A, B = "SYN.A", "SYN.B"


def projection(phase, signal, day, security, cents, status="OK"):
    values = (cents, round(Fraction(cents, 2)), cents, cents * 2) if cents is not None else ("",) * 4
    fields = ("source_cents", "m0_cents", "m1_cents", "m2_cents")
    return dict(zip(fields, map(str, values)), phase=phase, signal=signal, date=day, security_id=security,
                status=status)


def fixture():
    windows = [
        {"signal": S0, "execution": E0, "end": E0, "sessions": "1"},
        {"signal": S1, "execution": E1, "end": END, "sessions": "2"},
    ]
    prices = []
    layout = {key: [] for key in ("windows", "sessions", "marks", "closes", "execution", "conditional", "events")}
    layout["windows"] = windows
    for start, days in ((S0, (E0,)), (S1, (E1, END))):
        layout["sessions"].extend({"signal": start, "date": day} for day in days)
        for security in (A, B):
            cents = 101 if security == A else 200
            layout["marks"].append({"signal": start, "security_id": security, "nominal_mark_admitted": "1"})
            prices.append(projection("signal", start, start, security, cents))
            for day in days:
                known = not (day == END and security == B)
                status = "OK" if known else "UNKNOWN"
                for phase in ("close", "execution") if day == days[0] else ("close",):
                    table = "closes" if phase == "close" else phase
                    layout[table].append({"signal": start, "date": day, "security_id": security, "admissible": status})
                    prices.append(projection(phase, start, day, security, cents if known else None, status))
    case = {"signal": S1, "date": END, "security_id": B}
    layout["conditional"].append({**case, "scheduled": "2020-01-08", "scenario": "PLAN_CLOSE_3"})
    layout["events"].append({**case, "event_type": "dividends", "cash_failure": "True"})
    prices.append(projection("conditional_close", S1, END, B, 200, "SCENARIO_ONLY"))
    scales = [{"regime": regime, "date": day, "scale": scale} for day in (S0, E0, E1, END)
              for regime, scale in (("0", "1/2"), ("1", "1"), ("2", "2"))]
    return prices, scales, layout


class TestPhaseAudit(TestCase):
    def test_intersections_use_physical_date_and_keep_source_rows(self):
        prices, scales, layout = fixture()
        saved = deepcopy((prices, scales, layout))
        result = phase_audit(prices, scales, layout)
        self.assertEqual((prices, scales, layout), saved)
        summary = result["summary"]
        self.assertEqual((summary["signal_close_shared"], summary["execution_close_shared"]), (2, 4))
        self.assertEqual((summary["signal_close_known"], summary["execution_close_known"]), (2, 4))
        self.assertEqual((summary["prefix_checks"], summary["prefix_ok"], summary["prefix_pick_checks"]), (4, 4, 48))
        stitches = [row for row in result["rows"]["phase_intersections.csv"] if row["left_phase"] == "signal"]
        self.assertEqual(len(stitches), 2)
        self.assertTrue(all((row["left_signal"], row["right_signal"], row["date"]) == (S1, S0, S1)
                            for row in stitches))

    def test_altered_later_price_is_excluded_at_prior_signal(self):
        prices, scales, layout = fixture()
        before = phase_audit(prices, scales, layout)
        row = next(r for r in prices if r["phase"] == "execution" and r["date"] == E1 and r["security_id"] == A)
        row["m1_cents"] = "407"
        after = phase_audit(prices, scales, layout)
        cuts = after["rows"]["prefix_isolation.csv"]
        self.assertEqual(cuts[:3], before["rows"]["prefix_isolation.csv"][:3])
        self.assertEqual(cuts[-1]["status"], "STOP")
        self.assertEqual(cuts[-1]["pick_stop"], 1)
        close = [r for r in after["rows"]["phase_intersections.csv"] if r["left_phase"] == "execution" and r["date"] == E1]
        self.assertEqual({r["security_id"]: r["status"] for r in close}, {A: "STOP", B: "OK"})

    def test_later_layout_status_is_also_excluded_at_prior_signal(self):
        prices, scales, layout = fixture()
        before = phase_audit(prices, scales, layout)
        later = next(r for r in layout["execution"] if r["date"] == E1 and r["security_id"] == A)
        later["admissible"] = "UNKNOWN"
        row = next(r for r in prices if r["phase"] == "execution" and r["date"] == E1 and r["security_id"] == A)
        row.update(projection("execution", S1, E1, A, None, "UNKNOWN"))
        after = phase_audit(prices, scales, layout)
        self.assertEqual(after["rows"]["prefix_isolation.csv"][:3], before["rows"]["prefix_isolation.csv"][:3])
        self.assertEqual(after["rows"]["prefix_isolation.csv"][-1]["pick_unknown"], 4)
        self.assertEqual(after["summary"]["execution_close_conflicts"], 1)

    def test_valid_individual_values_can_conflict_on_same_physical_key(self):
        prices, scales, layout = fixture()
        target, = (i for i, row in enumerate(prices)
                   if row["phase"] == "execution" and row["date"] == E1 and row["security_id"] == A)
        prices[target] = projection("execution", S1, E1, A, 130)
        after = phase_audit(prices, scales, layout)
        affected, = (r for r in after["rows"]["phase_intersections.csv"] if r["status"] == "STOP")
        self.assertEqual((affected["security_id"], affected["reason"]), (A, "PHASE_VALUE_CONFLICT"))
        self.assertEqual(after["rows"]["coverage.csv"][-1]["phase_check"], "STOP")
        self.assertEqual(after["summary"]["projection_conflicts"], 0)

    def test_missing_projection_stays_unknown_and_other_keys_remain_known(self):
        prices, scales, layout = fixture()
        prices = [row for row in prices if not (
            row["phase"] == "execution" and row["date"] == E1 and row["security_id"] == A
        )]
        after = phase_audit(prices, scales, layout)
        self.assertEqual((after["summary"]["projection_missing"], after["summary"]["projection_conflicts"]), (1, 0))
        close = [r for r in after["rows"]["phase_intersections.csv"] if r["left_phase"] == "execution" and r["date"] == E1]
        self.assertEqual({r["security_id"]: r["status"] for r in close}, {A: "UNKNOWN", B: "OK"})
        self.assertEqual(after["rows"]["prefix_isolation.csv"][-1]["status"], "UNKNOWN")

    def test_duplicate_projection_stops_only_that_key(self):
        prices, scales, layout = fixture()
        row = next(r for r in prices if r["phase"] == "execution" and r["date"] == E1 and r["security_id"] == A)
        prices.append(dict(row))
        after = phase_audit(prices, scales, layout)
        self.assertEqual(after["summary"]["projection_conflicts"], 1)
        self.assertEqual({r["reason"] for r in after["rows"]["phase_issues.csv"]}, {"DUPLICATE_PRICE_PROJECTION"})
        self.assertEqual(after["rows"]["prefix_isolation.csv"][-1]["pick_stop"], 4)
        self.assertEqual(after["rows"]["prefix_isolation.csv"][-1]["pick_ok"], 12)

    def test_conditional_candidate_requires_event_and_never_uses_ordinary_channel(self):
        prices, scales, layout = fixture()
        candidate, = phase_audit(prices, scales, layout)["rows"]["conditional_proposals.csv"]
        self.assertEqual((candidate["proposal_status"], candidate["base_price_status"], candidate["ordinary_pick_status"]),
                         ("SCENARIO_ONLY", "UNKNOWN", "STOP"))
        self.assertFalse(candidate["planned_inside_calendar"])
        layout["events"].clear()
        result = phase_audit(prices, scales, layout)
        rejected, = result["rows"]["conditional_proposals.csv"]
        self.assertEqual((rejected["proposal_status"], rejected["base_price_status"], rejected["ordinary_pick_status"]),
                         ("STOP", "UNKNOWN", "STOP"))

    def test_all_pinned_windows(self):
        hq = Path(__file__).resolve().parents[3]

        def read(relative):
            with (hq / relative).open(newline="", encoding="utf-8") as stream:
                return list(csv.DictReader(stream))

        layout = {name: read(f"r71/layout/{name}.csv") for name in
                  ("windows", "sessions", "marks", "closes", "execution", "conditional", "events")}
        result = phase_audit(read("r72/prices/prices.csv"), read("r71/factors/scale.csv"), layout)
        summary = result["summary"]
        self.assertEqual((summary["windows"], summary["sessions"]), (12, 252))
        self.assertEqual((summary["signal_close_shared"], summary["signal_close_known"],
                          summary["signal_close_both_unknown"]), (435, 434, 1))
        self.assertEqual((summary["execution_close_shared"], summary["execution_close_known"],
                          summary["execution_close_both_unknown"]), (490, 489, 1))
        self.assertEqual((summary["prefix_ok"], summary["prefix_checks"], summary["prefix_pick_checks"]), (24, 24, 5880))
        self.assertEqual((summary["conditional_proposals"], summary["ordinary_conditional_stops"]), (3, 3))
        self.assertEqual(summary["projection_conflicts"], 0)
