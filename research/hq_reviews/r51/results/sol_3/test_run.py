import unittest

from run import (
    END, HERE, MODELS, VARIANTS, Sources, basis, book_closings, effect_tables,
    load_claims, load_levels, load_positions, order_report, rights_details, sign_report,
)

ROOT = HERE.parents[4]


class R51Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sources = Sources(ROOT)
        cls.positions = load_positions(sources)
        cls.panel = load_levels(sources)
        cls.claims = load_claims(sources, cls.positions)
        cls.levels, cls.cash = book_closings(cls.claims, cls.positions, cls.panel)
        cls.rights = rights_details(cls.claims, cls.positions)
        cls.masks, cls.accruals, cls.wealth, cls.keys = basis(cls.claims, cls.positions, cls.levels)
        cls.effects, cls.signs = effect_tables(cls.masks, cls.accruals, cls.wealth)

    def test_full_reconciles_every_panel_component(self):
        for model in MODELS:
            self.assertEqual(self.levels[model, "FULL"], self.panel[model, END])
        amounts = {(r["model"], r["variant"]): r["new_rights_micro"] for r in self.cash}
        for model, expected in (
            ("B", (208_400_000, 134_900_000, 23_750_000)),
            ("H", (179_685_000, 57_720_000, 86_300_000)),
            ("M", (175_410_000, 54_210_000, 82_400_000)),
        ):
            self.assertEqual(tuple(amounts[model, v] for v in VARIANTS), expected)

    def test_rights_distinguish_origin_and_types_of_trades(self):
        rows = {(r["model"], r["symbol"]): r for r in self.rights}
        self.assertEqual(len(rows), 27)
        self.assertEqual(len(rows), len(self.rights))
        cost = rows["B", "COST"]
        self.assertEqual((cost["trade_kind"], cost["old_amount_micro"], cost["exit_amount_micro"], cost["full_amount_micro"]),
                         ("ACTIVE_SALE", 22_100_000, 22_100_000, 0))
        self.assertEqual((cost["old_paid_micro"], cost["full_paid_micro"], cost["paid_conditional_date"]),
                         (22_100_000, 0, "2020-02-21"))
        fe = rows["H", "FE"]
        self.assertEqual((fe["trade_kind"], fe["old_shares_at_ex"], fe["full_shares_at_ex"], fe["active_effect_micro"]),
                         ("ACTIVE_BUY", 148, 175, 10_530_000))
        self.assertEqual((fe["paid_conditional_date"], fe["full_open_micro"]), ("", 68_250_000))
        ed = rows["H", "ED"]
        self.assertEqual((ed["trade_kind"], ed["mandatory_exit_effect_micro"], ed["active_effect_micro"]),
                         ("MANDATORY_EXIT", -61_965_000, 0))
        for model in MODELS:
            incoming = [r for (m, _), r in rows.items() if m == model and r["entry"] == "CARRIED_IN_V"]
            self.assertEqual({r["symbol"] for r in incoming}, {"LNT", "PAYX"})
            self.assertTrue(all(r["full_effect_micro"] == 0 for r in incoming))
        for row in self.rights:
            self.assertEqual(row["full_effect_micro"], row["mandatory_exit_effect_micro"] + row["active_effect_micro"])

    def test_delay_moves_cash_to_rights_and_cost_exclusion_is_distinct(self):
        for row in self.cash:
            delay = row["closed_carried_micro"] + row["closed_new_micro"]
            self.assertEqual(row["plan_cash_micro"] - row["delayed_all_cash_micro"], delay)
            self.assertEqual(row["delayed_all_open_rights_micro"] - row["plan_open_rights_micro"], delay)
            self.assertEqual(row["delayed_all_w_micro"], row["plan_w_micro"])
            self.assertEqual(row["delayed_all_cash_micro"] + row["delayed_all_open_rights_micro"] +
                             row["equity_at_end_micro"] + row["pending_at_end_micro"], row["plan_w_micro"])
            if row["variant"] == "FULL":
                self.assertEqual(row["min_cash_excluding_new_micro"], row["max_cash_excluding_new_micro"])
            if row["model"] == "B" and row["variant"] in ("OLD", "EXIT"):
                self.assertEqual(row["plan_cash_micro"] - row["min_cash_excluding_new_micro"], 22_100_000)

    def test_mask_extrema_match_signed_event_amounts_and_witnesses(self):
        self.assertEqual(len(self.masks), 128)
        self.assertEqual(len(set(self.masks)), len(self.masks))
        self.assertEqual(len(self.effects), 36)
        by_model = {(r["model"], r["event_key"]): r for r in self.rights if r["entry"] == "NEW_AFTER_03_02"}
        for row in self.effects:
            later, earlier = (variant.lower() for variant in row["contrast"].split("-"))
            left, right = row["pair"].split("-") if row["pair"] else (row["model"], None)

            def delta(model, key):
                claim = by_model[model, key]
                return claim[f"{later}_amount_micro"] - claim[f"{earlier}_amount_micro"]

            signed = {
                k: delta(left, k) - (delta(right, k) if right else 0)
                for k in self.masks[-1]
            }
            base = row["base_micro"]
            self.assertEqual(row["min_micro"], base - sum(value for value in signed.values() if value > 0))
            self.assertEqual(row["max_micro"], base - sum(value for value in signed.values() if value < 0))
            for bound in ("min", "max"):
                keys = self.masks[row[f"{bound}_mask"]]
                self.assertEqual(row[f"{bound}_micro"], base - sum(signed[key] for key in keys))
            self.assertEqual(row["pay_delay_only_micro"], base)

    def test_two_event_reversals_and_full_order_for_all_masks(self):
        rows = {(r["metric"], r["contrast"], r["pair"]): r for r in self.signs if r["pair"]}
        for pair, before, after in (
            ("B-H", 70_430_129, -51_534_871),
            ("B-M", 72_705_960, -48_494_040),
        ):
            row = rows["W_EFFECT", "FULL-OLD", pair]
            self.assertEqual((row["base_micro"], row["strict_reversal_micro"]), (before, after))
            self.assertEqual(row["strict_reversal_excluded_count"], 2)
            self.assertEqual(row["strict_reversal_mask"], 72)
            self.assertEqual((row["negative_masks"], row["equal_masks"], row["positive_masks"]), (8, 0, 120))
        order = order_report(self.masks, self.wealth)
        self.assertEqual(order["base_order"], "B>M>H")
        self.assertEqual([(r["order"], r["masks"]) for r in order["reachable_orders"]], [("B>M>H", 128)])
        self.assertEqual(order["nearest_to_tie"]["distance_micro"], 61_862_258)
        self.assertEqual(order["full_reversal"]["status"], "IMPOSSIBLE")

    def test_zero_baseline_has_separate_positive_and_negative_targets(self):
        masks = [(), ("a",), ("b",), ("a", "b")]
        result = sign_report([0, 5, -4, 1], masks)
        self.assertEqual(result["reversal_status"], "BASE_ZERO")
        self.assertEqual(result["first_positive_mask"], 1)
        self.assertEqual(result["first_negative_mask"], 2)
        self.assertEqual(result["first_tie_mask"], 0)
        boundary = sign_report([3, 0, 2, 1], masks)
        self.assertEqual((boundary["tie_status"], boundary["reversal_status"]), ("FOUND", "IMPOSSIBLE"))
        crossing = sign_report([3, -1, 2, 1], masks)
        self.assertEqual((crossing["tie_status"], crossing["reversal_status"]), ("IMPOSSIBLE", "FOUND"))


if __name__ == "__main__":
    unittest.main()
