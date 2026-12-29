from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from impact import analyze
from r97_sol1_evidence import (BUY_RATE, CENT, MODELS, START_MICRO, YEARS, check_packet, price_limit, read_book, shifted_price)
from r97_sol1_experiment import (ROUND, forced_refusal_probe, isolated_m_first, load_control, m_fixed_face, manifest, packet_rows)
from r97_sol1_report import ranges
from run import run


ROOT = Path(__file__).resolve().parents[5]
ZZ1, ZZ2, ZZ3 = (f"CUSIP.ZZ{i:07d}" for i in range(1, 4))


def fixture(changed: bool, days: list) -> dict:
    """Заполнить короткие журнальные пробы из вручную заданных остатков и подач"""
    out = dict(year="2019", model="M", synthetic=True, through="2018-12-31", daily=[], lots=[], orders=[], claims=[])
    signal, cash, nav = "2018-12-31", START_MICRO, START_MICRO
    for day, entries in days:
        reserve = gross = fees = slip = paid = 0
        out["through"] = day
        for sid, held, target, sent, fill, close, forced in entries:
            mark = 1000
            out["lots"].append(dict(signal=signal, date=day, security_id=sid, mark_cents=mark, nav_micro=nav,
                                    capital="1", held=held, target=target, desired=target-held,
                                    submitted=sent, filled=fill, forced=forced))
            if not sent:
                continue
            limit = price_limit(mark, sent)
            price = shifted_price(close, sent) if changed else close
            fee = abs(fill) * price * 3
            volume = abs(fill) * price * CENT
            out["orders"].append(dict(signal=signal, date=day, security_id=sid, order_change=sent, filled=fill,
                                      close_cents=close, price_cents=price, limit_cents=limit, fee_micro=fee))
            if sent > 0:
                reserve += sent * limit * BUY_RATE
                paid += volume + fee
            gross += volume
            fees += fee
            slip += fill * (price - close) * CENT
        cash -= paid
        nav -= fees + slip
        out["daily"].append(dict(date=day, signal=signal if entries else None, paid_micro=0, earned_micro=0,
                                 rights_micro=0, cash_micro=cash, nav_micro=nav, reserve_micro=reserve,
                                 gross_micro=gross, fees_micro=fees, slip_micro=slip))
        signal = day
    return out


class ImpactTests(unittest.TestCase):
    def test_numeric_changes_and_first_dates(self):
        base = fixture(False, [("2019-01-02", [(ZZ1, 0, 10, 10, 10, 1000, 0)])])
        changed = fixture(True, [("2019-01-02", [(ZZ1, 0, 9, 9, 9, 1000, 0)])])
        response = analyze(base, changed)
        self.assertEqual(response["status"], "OK")
        self.assertEqual(json.loads(json.dumps(response)), response)
        t, row = response["totals"], response["rows"][0]
        self.assertEqual((t["changed_targets"], t["changed_submissions"], t["changed_fills"]), (1, 1, 1))
        self.assertEqual((t["first_target_signal"], t["first_submission_signal"], t["first_fill_date"]),
                         ("2018-12-31", "2018-12-31", "2019-01-02"))
        self.assertEqual((row["delta_target"], row["delta_held"], row["delta_desired"]), (-1, 0, -1))
        self.assertEqual(t["min_buy_slack_micro"], 9 * (1050-1001) * BUY_RATE)

    def test_cash_cut_and_refusal_are_separate_contributions(self):
        first = "2019-01-02"
        base = fixture(False, [(first, [(ZZ1, 0, 9000, 9000, 9000, 1050, 0)])])
        changed = fixture(True, [(first, [(ZZ1, 0, 10000, 9520, 0, 1050, 0)])])
        result = analyze(base, changed)
        self.assertEqual(result["status"], "OK")
        row = result["rows"][0]
        self.assertEqual(row["delta_desired"], row["delta_target"]-row["delta_held"])
        self.assertEqual((row["delta_desired"], row["delta_cash_cut"], row["delta_submitted"]), (1000, 480, 520))
        self.assertEqual(row["delta_submitted"], row["delta_desired"]-row["delta_cash_cut"])
        self.assertEqual(row["delta_filled"], row["delta_submitted"]-row["delta_unfilled"])
        self.assertEqual((row["delta_filled"], row["changed_unfilled"]), (-9000, 9520))
        self.assertEqual(result["totals"]["min_buy_slack_micro"], 9520 * 1050 * BUY_RATE)

    def test_equal_target_and_changed_held_change_signed_submission(self):
        start, next_day = "2019-01-02", "2019-01-03"
        left = fixture(False, [(start, [(ZZ1, 0, 10, 10, 10, 1000, 0)]),
                               (next_day, [(ZZ1, 10, 9, -1, -1, 1000, 0)])])
        right = fixture(True, [(start, [(ZZ1, 0, 9, 9, 9, 1000, 0)]),
                               (next_day, [(ZZ1, 9, 9, 0, 0, 1000, 0)])])
        out = analyze(left, right)
        self.assertEqual(out["status"], "OK")
        row = out["rows"][1]
        self.assertFalse(row["target_changed"])
        self.assertTrue(row["submission_changed"])
        self.assertEqual((row["delta_target"], row["delta_held"], row["delta_desired"], row["delta_submitted"]), (0, -1, 1, 1))
        self.assertEqual((row["base_submitted"], row["changed_submitted"]), (-1, 0))

    def test_union_retains_zero_lots_without_inventing_targets_or_fills(self):
        day = "2019-01-02"
        left = fixture(False, [(day, [(ZZ1, 0, 0, 0, 0, 1000, 0), (ZZ2, 0, 5, 5, 5, 1000, 0)])])
        right = fixture(True, [(day, [(ZZ1, 0, 0, 0, 0, 1000, 0), (ZZ3, 0, 0, 0, 0, 1000, 0)])])
        out = analyze(left, right)
        self.assertEqual(out["status"], "OK")
        self.assertEqual([r["key_state"] for r in out["rows"]], ["COMMON", "REMOVED_KEY", "ADDED_KEY"])
        self.assertEqual((out["rows"][1]["changed_target"], out["rows"][2]["base_target"]), (None, None))
        self.assertEqual(out["rows"][2]["changed_target"], 0)
        self.assertEqual(out["totals"]["changed_targets"], 2)
        self.assertEqual(out["totals"]["changed_submissions"], 1)
        self.assertEqual(out["totals"]["changed_fills"], 1)
        self.assertIsNone(out["totals"]["min_buy_slack_micro"])

    def test_added_refused_order_is_not_an_execution(self):
        day = "2019-01-02"
        base = fixture(False, [(day, [(ZZ1, 0, 0, 0, 0, 1050, 0)])])
        changed = fixture(True, [(day, [(ZZ1, 0, 1, 1, 0, 1050, 0)])])
        out = analyze(base, changed)["totals"]
        self.assertEqual((out["changed_targets"], out["changed_submissions"], out["changed_fills"]), (1, 1, 0))
        self.assertIsNone(out["first_fill_date"])

    def test_buy_at_exact_p_limit_uses_full_reserve(self):
        day = "2019-01-02"
        base = fixture(False, [(day, [(ZZ1, 0, 1, 1, 1, 1048, 0)])])
        changed = fixture(True, [(day, [(ZZ1, 0, 1, 1, 1, 1048, 0)])])
        result = analyze(base, changed)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["rows"][0]["changed_price_cents"], 1050)
        self.assertEqual(result["totals"]["min_buy_slack_micro"], 0)
        self.assertIsNone(result["totals"]["first_target_signal"])
        self.assertIsNone(result["totals"]["first_submission_signal"])
        self.assertIsNone(result["totals"]["first_fill_date"])

    def test_cut_uses_only_signal_cash_net_of_posted_payment(self):
        signal, day = "2019-01-02", "2019-01-03"
        limit = 1050
        unit = limit * BUY_RATE
        sent = START_MICRO // unit - 1
        previous = dict(cash_micro=START_MICRO, paid_micro=unit, nav_micro=START_MICRO)
        lots = {ZZ1: dict(held=0, target=10_000, desired=10_000, submitted=sent, filled=sent,
                          mark_cents=1000, nav_micro=START_MICRO, capital="1", forced=0)}
        orders = {ZZ1: dict(order_change=sent, filled=sent, limit_cents=limit, close_cents=1000, price_cents=1000,
                            fee_micro=sent*3000)}
        daily = dict(reserve_micro=sent*unit, gross_micro=sent*1000*CENT, fees_micro=sent*3000,
                     slip_micro=0, paid_micro=5_000_000_000, released_micro=7_000_000_000)
        packet, _, _ = check_packet("probe", day, signal, daily, previous, {}, lots, orders, False)
        self.assertEqual(packet.cash, START_MICRO-unit)
        self.assertEqual(packet.buy_reserve, sent*unit)
        self.assertEqual(packet.posted, unit)

    def test_missing_prices_and_known_contradictions_are_distinct(self):
        entries = [("2019-01-02", [(ZZ1, 0, 3, 3, 3, 1000, 0)])]
        left, right = fixture(False, entries), fixture(True, entries)
        absent = deepcopy(right)
        del absent["orders"][0]["price_cents"]
        self.assertEqual(analyze(left, absent)["status"], "UNKNOWN")
        nonpositive = deepcopy(right)
        nonpositive["orders"][0]["price_cents"] = 0
        self.assertEqual(analyze(left, nonpositive)["status"], "STOP")
        reserve = deepcopy(right)
        reserve["daily"][0]["reserve_micro"] -= 1
        self.assertEqual(analyze(left, reserve)["status"], "STOP")
        stale_price = deepcopy(right)
        stale_price["orders"][0]["price_cents"] = 1000
        self.assertEqual(analyze(left, stale_price)["status"], "STOP")

    def test_rejects_non_synthetic_prefix_and_injected_future_row(self):
        entries = [("2019-01-02", [(ZZ1, 0, 3, 3, 3, 1000, 0)])]
        left, right = fixture(False, entries), fixture(True, entries)
        market = deepcopy(right)
        market["lots"][0]["security_id"] = "FOREIGN"
        self.assertEqual(analyze(left, market)["status"], "STOP")
        self.assertEqual(analyze(left, right | {"synthetic": False})["status"], "STOP")
        self.assertEqual(analyze(left, right | {"through": "2019-01-03"})["status"], "STOP")
        future = deepcopy(right)
        future["daily"].append({"date": "2019-01-03", "nav_micro": None})
        res = analyze(left, future)
        self.assertEqual(res["status"], "STOP")
        self.assertIn("префикса", res["issues"][0]["reason"])
        self.assertEqual(analyze(fixture(False, []), fixture(True, []))["status"], "UNKNOWN")

    def test_known_zero_right_does_not_duplicate_a_claim(self):
        day = "2019-01-02"
        left, right = fixture(False, [(day, [])]), fixture(True, [(day, [])])
        entry = dict(security_id=ZZ1, origin=day, amount_micro=0, pay_close=None)
        right["claims"].append(entry)
        out = analyze(left, right)
        self.assertEqual(out["status"], "OK")
        self.assertIsNone(out["totals"]["min_buy_slack_micro"])
        right["claims"].append(entry)
        self.assertEqual(analyze(left, right)["status"], "STOP")

    def test_required_exit_refusal_preserves_prefix_and_blocks_next_decision(self):
        first, second, third = "2019-01-02", "2019-01-03", "2019-01-04"
        buy = [(ZZ1, 0, 10, 10, 10, 1000, 0)]
        left_exit = [(ZZ1, 10, 0, -10, -10, 950, 1)]
        right_exit = [(ZZ1, 10, 0, -10, 0, 950, 1)]
        left = fixture(False, [(first, buy), (second, left_exit)])
        right = fixture(True, [(first, buy), (second, right_exit)])
        result = analyze(left, right)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["totals"]["first_fill_date"], second)
        left_later = fixture(False, [(first, buy), (second, left_exit), (third, [(ZZ1, 0, 0, 0, 0, 1000, 0)])])
        right_later = fixture(True, [(first, buy), (second, right_exit), (third, [(ZZ1, 10, 0, -10, -10, 1000, 1)])])
        result = analyze(left_later, right_later)
        self.assertEqual(result["status"], "STOP")
        self.assertIn("обязательного выхода", result["issues"][0]["reason"])


class ControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        hashes = manifest(ROOT)
        cls.controls = {(year, model): load_control(ROOT, hashes, year, model)[0] for year in YEARS for model in MODELS}
        cls.books = {key: read_book(path, label="/".join(key), changed=False) for key, path in cls.controls.items()}
        cls.rows = [row for book in cls.books.values() for row in packet_rows(book)]

    def test_all_saved_buy_packets_and_year_extremes(self):
        self.assertEqual(len(self.rows), 72)
        self.assertTrue(all(row["buy_orders"] > 0 for row in self.rows))
        self.assertEqual(sum(row["shifted_limit_refusals"] for row in self.rows), 0)
        for row in self.rows:
            self.assertEqual(row["cash_after_reserve_micro"], row["cash_on_signal_micro"]-row["reserve_micro"])
            self.assertGreaterEqual(row["cash_after_reserve_micro"], 0)
            self.assertEqual(row["shifted_slack_with_limit_micro"], row["reserve_micro"]-row["shifted_payment_with_limit_micro"])
        extremes = [row for row in ranges(self.rows) if row["model"] == "ALL"]
        self.assertEqual([row["buy_packets"] for row in extremes], [36, 36])
        self.assertEqual([row["p_min_slack_micro"] for row in extremes], [312263651, 312263651])
        self.assertEqual([row["p_max_slack_micro"] for row in extremes], [1931039138, 1913873990])

    def test_reference_packet_keeps_future_sale_and_payment_separate(self):
        row = next(r for r in self.rows if r["year"] == "2019" and r["model"] == "M" and r["signal"] == "2019-01-31")
        self.assertEqual(row["reserve_micro"], 42048700827)
        self.assertEqual(row["buy_paid_c_micro"], 40069457232)
        self.assertEqual(row["shifted_slack_with_limit_micro"], 1929148571)
        self.assertEqual(row["cash_on_signal_micro"], 93619216339)
        self.assertEqual(row["sale_gross_c_micro"], 6420100000)
        self.assertEqual(row["paid_on_execution_day_micro"], 147250000)

    def test_deferred_refusal_releases_full_reserve_of_the_order(self):
        probe = forced_refusal_probe(self.books["2019", "M"])
        self.assertEqual((probe["last_allowed_close_cents"], probe["last_allowed_p_cents"],
                          probe["first_refused_close_cents"], probe["first_refused_p_cents"]), (999, 1000, 1000, 1001))
        self.assertEqual(probe["extra_released_by_refusal_micro"], 10513153000)
        self.assertEqual(probe["extra_released_by_refusal_micro"], probe["order_reserve_micro"])
        self.assertEqual(probe["hypothetical_overpayment_micro"], 10513153)

    def test_same_first_cost_reaches_different_lot_cells(self):
        for year in YEARS:
            result, loss = isolated_m_first(self.controls[year, "M"])
            self.assertEqual(result["status"], "OK")
            self.assertEqual(loss, 11783534)
            totals = result["totals"]
            self.assertEqual((totals["changed_targets"], totals["changed_submissions"], totals["changed_fills"]), (0, 0, 0))
            self.assertEqual(totals["min_buy_slack_micro"], 312263651)
            rows = m_fixed_face(self.books[year, "M"], loss)
            focus = next(row for row in rows if row["security_id"] == "CUSIP.ZZ0000004")
            before, after = (1051, 1050) if year == "2019" else (1053, 1053)
            self.assertEqual((focus["base_target_shares"], focus["conditional_target_shares"]), (before, after))
            self.assertEqual(focus["conditional_submitted_shares"], after)
            self.assertLess(focus["conditional_raw_reserve_micro"], focus["conditional_cash_micro"])

    def test_exact_lot_boundary_is_inclusive(self):
        book = self.books["2019", "M"]
        initial = next(row for row in m_fixed_face(book, 0) if row["security_id"] == "CUSIP.ZZ0000004")
        touch = Fraction(initial["nav_loss_to_touch_lower_q_micro"])
        self.assertEqual(touch, 6432840)
        at = next(row for row in m_fixed_face(book, int(touch)) if row["security_id"] == "CUSIP.ZZ0000004")
        after = next(row for row in m_fixed_face(book, int(touch) + 1) if row["security_id"] == "CUSIP.ZZ0000004")
        self.assertEqual(at["conditional_target_shares"], 1051)
        self.assertEqual(after["conditional_target_shares"], 1050)

    def test_runner_marks_unavailable_or_corrupt_inputs_preserving_verified_control(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            rel = ROUND / "sol_1.sha256"
            target = root / rel
            target.parent.mkdir(parents=True)
            target.write_bytes((ROOT / rel).read_bytes())
            rel = ROUND / "shared/2019_M.json"
            target = root / rel
            target.parent.mkdir()
            target.write_bytes((ROOT / rel).read_bytes())
            out = root / "partial"
            self.assertEqual(run(root, out), 0)
            result = json.loads((out / "summary.json").read_bytes())
            self.assertEqual((result["status"], result["packets"], result["adaptive_r97"]), ("UNKNOWN", 12, "UNKNOWN"))
            self.assertEqual(len(result["isolated_first"]), 1)
            target.write_bytes(b"corrupted")
            out = root / "stop"
            self.assertEqual(run(root, out), 1)
            self.assertEqual(json.loads((out / "summary.json").read_bytes())["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
