import csv
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from api import integer, iso_day, packet
from run import BASE, _t_paid, calculate, verify_inputs, write_result


ROOT = Path(__file__).resolve().parents[5]


def _state(cash=0, unknown=False, **positions):
    return dict(model="H", date="2020-01-31", positions=positions,
                known_cash_micro=cash, cash_unknown=unknown)


def _order(issue, held, sent, limit=1, exit_required="False", **overrides):
    row = dict(model="H", signal="2020-01-31", execution="2020-02-03", issue=issue, held=str(held),
               sent=str(sent), limit_cents=str(limit), required_exit=exit_required)
    return row | overrides


class PacketTests(unittest.TestCase):
    def test_exact_reserve_and_equality_cover_even_with_cash_unknown(self):
        order = _order("2", 0, 3, 101)
        reserve = 3_030_909
        for unknown in (False, True):
            with self.subTest(unknown=unknown):
                result = packet(_state(reserve, unknown), [order])
                self.assertEqual((result["reserve_micro"], result["known_margin_micro"], result["coverage"]),
                                 (reserve, 0, "COVERED"))
                self.assertEqual(result["post_if_all"], {"2": 3})

    def test_known_shortfall_and_unknown_cash_are_different(self):
        rows = [_order("2", 0, 1)]
        for unknown, status in ((False, "SHORT"), (True, "UNKNOWN")):
            with self.subTest(unknown=unknown):
                check = packet(_state(10_002, unknown) | {"pending_micro": 900_000, "known_rights_micro": 900_000}, rows)
                self.assertEqual((check["known_margin_micro"], check["coverage"]), (-1, status))
                self.assertEqual(check["post_if_all"], {"2": 1})

    def test_sales_and_existing_receivables_do_not_fund_purchases(self):
        initial = _state(0, False, old=100)
        rows = [_order("old", 100, -100, 300, "True"), _order("buy", 0, 1, 200)]
        result = packet(initial, rows)
        self.assertEqual((result["reserve_micro"], result["coverage"]), (2_000_600, "SHORT"))
        self.assertEqual(result["post_if_all"], {"buy": 1})

    def test_required_exit_and_untouched_positions_do_not_mutate_input(self):
        state = _state(500_000, False, sell=5, add=2, outside=9, trim=3)
        rows = [_order("sell", 5, -5, exit_required="True"), _order("add", 2, 1),
                _order("trim", 3, -1), _order("new", 0, 2)]
        untouched = deepcopy((state, rows))
        out = packet(state, rows)
        self.assertEqual(out["post_if_all"], {"add": 3, "new": 2, "outside": 9, "trim": 2})
        self.assertEqual(packet(state, list(reversed(rows))), out)
        self.assertEqual((state, rows), untouched)

    def test_wrong_held_missing_lot_and_forthcoming_shares_are_rejected(self):
        state = _state(1_000, False, existing=2) | {"delivery_claims": {"undelivered": 10}}
        for row in (_order("existing", 3, -1), _order("existing", 2, -3),
                    _order("undelivered", 0, -1), _order("undelivered", 10, -1)):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "submitted"):
                packet(state, [row])
        buy_then_sell = [_order("undelivered", 0, 1), _order("undelivered", 0, -1)]
        with self.assertRaisesRegex(ValueError, "повтор"):
            packet(state, buy_then_sell)

    def test_invalid_required_exit_zero_limit_and_wrong_sign(self):
        for row in (_order("old", 5, -4, exit_required="True"), _order("old", 5, 1, exit_required="True"),
                    _order("old", 5, 0), _order("old", 5, -1, 0),
                    _order("old", 5, -1, exit_required="yes")):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "submitted"):
                packet(_state(10_000, old=5), [row])

    def test_physical_slice_rejects_outcomes_and_mixed_packets(self):
        for extra in ("filled", "close_cents", "fee_micro", "release"):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "поля результата"):
                packet(_state(), [_order("one", 0, 1, **{extra: ""})])
        with self.assertRaisesRegex(ValueError, "другому пакету"):
            packet(_state(), [_order("one", 0, 1, model="M")])
        with self.assertRaisesRegex(ValueError, "плановая сессия"):
            packet(_state(), [_order("one", 0, 1), _order("two", 0, 1, execution="2020-02-04")])
        with self.assertRaisesRegex(ValueError, "плановая сессия"):
            packet(_state(), [_order("one", 0, 1, execution="2020-01-31")])

    def test_empty_packet_and_structural_fields(self):
        self.assertEqual(packet(_state(0, False, old=3), [])["post_if_all"], {"old": 3})
        with self.assertRaisesRegex(ValueError, "state"):
            packet({"model": "H"}, [])
        with self.assertRaisesRegex(ValueError, "state.positions"):
            packet(_state(0, False, old=0), [])
        with self.assertRaisesRegex(ValueError, "submitted"):
            packet(_state(), [{"issue": "1"}])
        with self.assertRaisesRegex(ValueError, "limit_cents"):
            packet(_state(), [_order("one", 0, 1, limit_cents="5.25")])


class ProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (cls.packets, cls.lots, cls.scenarios), cls.receipt = calculate(ROOT)

    def test_all_packages_reconcile_reserve_and_inputs(self):
        self.assertEqual((len(self.packets), self.receipt["submissions"], self.receipt["buys"],
                          self.receipt["sells"], self.receipt["required_exits"]), (36, 431, 271, 160, 90))
        self.assertEqual((self.receipt["reserve_matches"], self.receipt["archived_covered"],
                          self.receipt["preserved_positions_without_orders"]), (36, 36, 78))
        self.assertTrue(all(row["reserve_micro"] == row["reference_reserve_micro"] for row in self.packets))
        self.assertTrue(all(row["held"] == row["post_if_all"] for row in self.lots if not row["has_order"]))

    def test_t_removal_and_lower_cash_still_cover_all_three(self):
        expected = {
            "H": (86_320_000, 12_863_978_036, 22_400_732_310, 9_536_754_274),
            "B": (108_160_000, 30_933_377_230, 31_141_916_222, 208_538_992),
            "M": (86_840_000, 14_276_831_765, 22_635_403_481, 8_358_571_716),
        }
        for row in self.scenarios:
            self.assertEqual((row["issue"], row["origin"], row["recorded_paid_date"]),
                             ("3", "2020-10-08", "2020-11-02"))
            self.assertEqual(tuple(row[key] for key in ("recorded_paid_micro", "reserve_micro",
                             "known_cash_without_t_micro", "known_margin_without_t_micro")), expected[row["model"]])
            self.assertEqual((row["coverage_if_credit_excluded"], row["coverage_if_credit_unconfirmed"]),
                             ("COVERED", "COVERED"))

    def test_october_slice_has_no_t_payment_and_outcomes_are_unnamed(self):
        self.assertEqual(_t_paid(ROOT / BASE / "shared", "2020-10-30", integer, iso_day), {})
        self.assertFalse(any(path.endswith("/outcomes.csv") for path in self.receipt["input_sha256"]))

    def test_outputs_and_manifest_gate(self):
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            (temp / BASE).mkdir(parents=True)
            (temp / BASE / "sol_1.sha256").write_text("different manifest\n")
            with self.assertRaisesRegex(ValueError, "STOP: опись"):
                verify_inputs(temp)
            out = temp / "output"
            write_result(ROOT, out)
            with (out / "t_sensitivity.csv").open(newline="", encoding="utf-8") as file:
                focus = next(row for row in csv.DictReader(file) if row["model"] == "B")
            self.assertEqual(focus["known_margin_without_t_micro"], "208538992")
            receipt = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["limits"]["actual_t_credit"], "UNKNOWN")
            self.assertEqual(receipt["limits"]["new_submission"], "STOP")


if __name__ == "__main__":
    unittest.main()
