import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import panel, prepare, select_panel
from r130 import feed
from run import _coverage, _v16_status


DAY = feed.FIRST


def current(permno=None, cusip=None, rank=1, **changes):
    values = dict.fromkeys(feed.FIELDS, 1)
    values["volatility_63_annualized"] = rank
    return {"permno": permno, "cusip": cusip, "reason": "UNIQUE", "values": values, **changes}


def past(permno=None, cusip=None, known=True, **changes):
    return {
        "permno": permno, "cusip": cusip, "reason": "UNIQUE",
        "snapshot": 0 if known else None, "early_s03": None, "any_known": known,
        **changes,
    }


def frame(entries):
    return {"day": DAY, "members": entries}


def history(rows):
    days = feed.dates_for(DAY)
    first = feed.MONTHS[feed.MONTHS.index(days[0]) - 1]
    return tuple(
        {"start": start, "day": end, "rows": rows(index) if callable(rows) else rows}
        for index, (start, end) in enumerate(zip((first, *days[:-1]), days, strict=True))
    )


class PanelTest(unittest.TestCase):
    def test_three_distinct_gaps_require_intersection_of_all_selected(self):
        names = ("AA", "BB", "CC")
        signal = frame({name: current(permno=str(index), rank=index + 1) for index, name in enumerate(names)})
        pairs = history(lambda index: {
            name: past(permno=str(offset), known=not 12 * offset <= index < 12 * (offset + 1))
            for offset, name in enumerate(names)
        })
        originally = deepcopy((signal, pairs))
        _, order, masks, reasons = prepare(signal, pairs)
        for ticker in order:
            self.assertEqual(masks["BASE"][ticker].bit_count(), 48)
        self.assertEqual((masks["BASE"]["AA"] & masks["BASE"]["CC"]).bit_count(), 36)
        self.assertEqual((masks["BASE"]["BB"] & masks["BASE"]["CC"]).bit_count(), 36)
        self.assertEqual(reasons["LINKED"], 180)
        result = panel(signal, pairs, "BASE", 36)
        self.assertEqual(result["selected"], ("AA", "BB"))
        self.assertEqual(len(result["common"]), 36)
        self.assertEqual(len(result["baseline"]), 24)
        self.assertEqual(result["status"], "THIN")
        self.assertEqual((signal, pairs), originally)

    def test_exact_key_tracks_rename_and_ignores_name_reuse(self):
        signal = frame({"NEW": current(permno="008")})
        pairs = history({"OLD": past(permno="008"), "NEW": past(permno="010")})
        result = panel(signal, pairs, "BASE", 60)
        self.assertEqual(result["selected"], ("NEW",))
        self.assertEqual(result["common"], feed.dates_for(DAY))

    def test_same_name_without_past_key_has_no_history(self):
        signal = frame({"AA": current(permno="008")})
        pairs = history({"AA": past()})
        result = panel(signal, pairs, "BASE", 36)
        self.assertEqual((result["selected"], result["baseline"], result["status"]), ((), (), "EMPTY"))

    def test_v16_empty_with_no_current_key(self):
        signal = frame({"AA": current()})
        result = panel(signal, history({"AA": past(permno="008")}), "ANY", 36)
        self.assertEqual(result, {"selected": (), "common": (), "baseline": (), "status": "EMPTY"})

    def test_both_filled_spaces_must_agree(self):
        signal = frame({"AA": current(permno="008", cusip="CUSIP.TESTAA")})
        pairs = history({"BB": past(permno="008", cusip="CUSIP.TESTBB")})
        _, _, masks, reasons = prepare(signal, pairs)
        self.assertEqual(masks["BASE"]["AA"], 0)
        self.assertEqual(reasons["OTHER_KEY_DIFFERS"], 60)

    def test_competing_forward_matches_are_rejected(self):
        signal = frame({"AA": current(permno="008", cusip="CUSIP.TESTAA")})
        pairs = history({"BB": past(permno="008"), "CC": past(cusip="CUSIP.TESTAA")})
        _, _, masks, reasons = prepare(signal, pairs)
        self.assertEqual(masks["BASE"]["AA"], 0)
        self.assertEqual(reasons["COMPETING_LINK"], 60)

    def test_competing_reverse_matches_are_rejected(self):
        signal = frame({"AA": current(permno="008"), "BB": current(cusip="CUSIP.TESTAA")})
        pairs = history({"CC": past(permno="008", cusip="CUSIP.TESTAA")})
        _, _, masks, reasons = prepare(signal, pairs)
        self.assertEqual(set(masks["BASE"].values()), {0})
        self.assertEqual(reasons["COMPETING_LINK"], 120)

    def test_repeated_key_among_all_members_matters(self):
        row = current(permno="008")
        not_ranked = current(permno="008")
        not_ranked["values"]["volatility_21_annualized"] = 0
        signal = frame({"AA": row, "FILTERED": not_ranked})
        pairs = history({"PAST": past(permno="008")})
        _, order, masks, reasons = prepare(signal, pairs)
        self.assertEqual(order, ("AA",))
        self.assertEqual(masks["BASE"]["AA"], 0)
        self.assertEqual(reasons["CURRENT_SHARED_KEY"], 60)

    def test_repeated_historical_ownership_is_rejected(self):
        signal = frame({"AA": current(permno="008")})
        pairs = history({"PAST": past(permno="008"), "OTHER": past(permno="008", known=False)})
        _, _, masks, reasons = prepare(signal, pairs)
        self.assertEqual(masks["BASE"]["AA"], 0)
        self.assertEqual(reasons["PAST_SHARED_KEY"], 60)

    def test_sporadic_identity_status_blocks_its_month(self):
        signal = frame({"AA": current(permno="008")})
        pairs = history(lambda index: {
            "PAST": past(permno="008", reason="PERMNO:UNIQUE|CUSIP:AMBIGUOUS" if index == 2 else "UNIQUE"),
        })
        _, _, masks, reasons = prepare(signal, pairs)
        self.assertEqual(masks["BASE"]["AA"].bit_count(), 59)
        self.assertEqual(reasons["PAST_DISPUTED"], 1)
        disputed = frame({"AA": current(permno="008", status="SHARED_ID")})
        self.assertEqual(panel(disputed, pairs, "BASE", 36)["selected"], ())

    def test_early_source_changes_only_before_february_1995(self):
        signal = frame({"AA": current(permno="008")})
        pairs = history({"PAST": past(permno="008", known=False, early_s03=0, any_known=True)})
        prepared = prepare(signal, pairs)
        masks = prepared[2]
        self.assertEqual(masks["BASE"]["AA"], 0)
        self.assertEqual(masks["EARLY"]["AA"].bit_count(), 38)
        self.assertEqual(masks["ANY"]["AA"].bit_count(), 60)
        self.assertEqual(len(panel(signal, pairs, "EARLY", 36)["common"]), 38)

    def test_missing_month_and_wrong_dates_are_distinct(self):
        signal = frame({"AA": current(permno="008")})
        pairs = history(lambda index: {} if index == 25 else {"PAST": past(permno="008")})
        result = panel(signal, pairs, "BASE", 60)
        self.assertEqual((result["selected"], len(result["baseline"])), ((), 59))
        with self.assertRaisesRegex(ValueError, "60"):
            panel(signal, pairs[:-1], "BASE", 36)
        for last in ({**pairs[-1], "day": DAY}, {**pairs[-1], "start": pairs[-1]["day"]}):
            with self.subTest(last_day=last["day"]), self.assertRaisesRegex(ValueError, "границы"):
                panel(signal, (*pairs[:-1], last), "BASE", 36)

    def test_cache_follows_visible_pair_object(self):
        signal = frame({"AA": current(permno="008")})
        pairs = history({"PAST": past(permno="008")})
        cache = {}
        self.assertEqual(prepare(signal, pairs, cache)[2]["BASE"]["AA"].bit_count(), 60)
        changed = (*pairs[:-1], {**pairs[-1], "rows": {"PAST": past(permno="008", known=False)}})
        self.assertEqual(prepare(signal, changed, cache)[2]["BASE"]["AA"].bit_count(), 59)

    def test_import_as_named_module(self):
        spec = spec_from_file_location("r130_integration", Path(__file__).with_name("api.py"))
        api = module_from_spec(spec)
        spec.loader.exec_module(api)
        self.assertEqual(api.panel(frame({}), history({}), "BASE", 36)["status"], "EMPTY")


class SelectionTest(unittest.TestCase):
    def test_alternate_order_recovers_eight_without_using_later_data(self):
        ordered = tuple("ABCDEFGHI")
        weak = (1 << 36) - 1
        strong = ((1 << 60) - 1) ^ ((1 << 8) - 1)
        masks = {name: strong for name in ordered}
        masks["A"] = weak
        days = feed.dates_for(DAY)
        greedy = select_panel(days, ordered, masks, 36)
        alternative = select_panel(days, ordered, masks, 36, by_coverage=True)
        self.assertEqual(greedy["selected"], ("A",))
        self.assertEqual(alternative["selected"], ordered[1:])
        self.assertEqual(alternative["status"], "OK")
        self.assertEqual(greedy["baseline"], alternative["baseline"])

    def test_v16_flags_distinguish_small_size_and_history(self):
        self.assertEqual(_v16_status(0, 0, 36), "EMPTY")
        self.assertEqual(_v16_status(7, 60, 36), "THIN")
        self.assertEqual(_v16_status(8, 24, 36), "HISTORY_SHORT")
        self.assertEqual(_v16_status(8, 36, 36), "OK")

    def test_coverage_counts_ready_years_by_end_and_gap_by_signal(self):
        years = range(2001, 2003)
        rows = []
        for year in years:
            for month in range(1, 13):
                signal = f"{year - 1}-12-31" if month == 1 else f"{year}-{month - 1:02d}-28"
                rows.append({
                    "sample": "BASE", "threshold": 36, "signal": signal, "end": f"{year}-{month:02d}-28",
                    "j16_status": "EMPTY" if year == 2002 and month == 1 else "OK",
                    "j16_count": 0 if year == 2002 and month == 1 else 8, "j16_cash": 1,
                })
        result = _coverage(rows, "J16")
        self.assertEqual((result["years_12"], result["years"]), (1, 2))
        self.assertEqual(result["first_gap_after_ready"], "2001-12-31")
        self.assertEqual((result["longest_months"], result["longest_end"]), (12, "2001-12-28"))


if __name__ == "__main__":
    unittest.main()
