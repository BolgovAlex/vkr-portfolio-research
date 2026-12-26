import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from bridge import CERT_FIELDS, EVENT_FIELDS, FE, certified_events, entitlements, load_certificate, rows
from run import (
    HERE, R54, diagnostic_inputs, encode_csv, income_tables, mask_tables, missing_declarations, tick_tables,
)

ROOT = HERE.parents[4]
FOLDER = ROOT / R54
BUYER = "CUSIP.00206R102"
SELLER = "CUSIP.233331107"
JNJ = "CUSIP.478160104"


class EntitlementsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.witness = load_certificate(FOLDER)
        cls.income, cls.journal, cls.strict = income_tables(FOLDER)
        cls.tickets, cls.quotes, cls.price_count = diagnostic_inputs(FOLDER, cls.witness)

    def test_api_uses_opening_positions_and_keeps_distinct_keys(self):
        for model, before, earned, paid, end in (
            ("H", 86_300_000, 10_940_000, 68_250_000, 28_990_000),
            ("B", 23_750_000, 15_920_000, 0, 39_670_000),
            ("M", 82_400_000, 10_940_000, 64_350_000, 28_990_000),
        ):
            keep = entitlements(FOLDER, model, "KEEP")
            close = entitlements(FOLDER, model, "PLAN_CLOSE")
            self.assertEqual(close, dict(old_micro=before, earned_micro=earned, paid_micro=paid,
                                         open_micro=end, open_count=8))
            self.assertEqual(keep, dict(old_micro=before, earned_micro=earned, paid_micro=0,
                                        open_micro=end+paid, open_count=9))
            self.assertTrue(all(type(v) is int for v in close.values()))
            b = [r for r in self.journal if r["model"] == model and r["policy"] == "PLAN_CLOSE"]
            jnj = {r["origin"]: r["kind"] for r in b if r["security_id"] == JNJ}
            self.assertEqual(jnj, {"2020-02-24": "OLD", "S": "NEW"})
            fe = next(r for r in b if r["security_id"] == FE)
            self.assertEqual((fe["status"], fe["paid_micro"]), ("PAID_CONDITIONAL", paid))
            zero = next(r for r in b if r["security_id"] == BUYER)
            self.assertEqual((zero["held_before"], zero["open_micro"], zero["status"]), (0, 0, "OPEN"))

    def test_strict_precedes_reads_and_prices_are_not_a_rights_input(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            for model in ("H", "B", "M"):
                with self.assertRaisesRegex(ValueError, "FE_NONSESSION"):
                    entitlements(folder, model, "STRICT")
            for name in ("certificate.csv", "events.csv", "universe.csv", "packets.csv", "old.csv"):
                (folder / name).write_bytes((FOLDER / name).read_bytes())
            self.assertEqual(entitlements(folder, "B", "KEEP")["earned_micro"], 15_920_000)
            with self.assertRaisesRegex(ValueError, "режим"):
                entitlements(folder, "B", "NEXT_CLOSE")

    def test_exact_packet_keys_allow_reordering_and_reject_same_count_substitution(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            for name in ("certificate.csv", "events.csv", "universe.csv", "old.csv"):
                (folder / name).write_bytes((FOLDER / name).read_bytes())
            body = (FOLDER / "packets.csv").read_bytes()
            records = rows(body, "packets.csv", ("model", "security_id", "held"))
            fields = list(records[0])
            (folder / "packets.csv").write_bytes(encode_csv(fields, reversed(records)))
            for model in ("H", "B", "M"):
                self.assertEqual(entitlements(folder, model, "KEEP"), entitlements(FOLDER, model, "KEEP"))

            jnj = next(row for row in records if row["model"] == "H" and row["security_id"] == JNJ)
            self.assertEqual(jnj["held"], "19")
            jnj.update(security_id="CUSIP.025537101", held="0")
            (folder / "packets.csv").write_bytes(encode_csv(fields, records))
            with self.assertRaisesRegex(ValueError, r"состав сохраненных позиций H.*CUSIP\.478160104.*CUSIP\.025537101"):
                entitlements(folder, "H", "KEEP")

    def test_byte_hash_version_scope_and_count_are_validated(self):
        universe = (FOLDER / "universe.csv").read_bytes()
        events = (FOLDER / "events.csv").read_bytes()
        certificate = (FOLDER / "certificate.csv").read_bytes()
        with self.assertRaisesRegex(ValueError, "SHA-256 events.csv"):
            certified_events(certificate, universe, events+b"\n")
        with self.assertRaisesRegex(ValueError, "SHA-256 universe.csv"):
            certified_events(certificate, universe+b"\n", events)
        baseline = rows(certificate, "certificate.csv", CERT_FIELDS)[0]
        for field, altered in (("data_version", "TEST_V2"), ("scope", "MARKET"), ("authorization", "GRANTED")):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "версия, сессия или область"):
                certified_events(encode_csv(CERT_FIELDS, [dict(baseline, **{field: altered})]), universe, events)
        with self.assertRaisesRegex(ValueError, "число событий"):
            certified_events(encode_csv(CERT_FIELDS, [dict(baseline, cash_events="2")]), universe, events)

    def test_duplicated_none_cannot_replace_another_declaration(self):
        universe = (FOLDER / "universe.csv").read_bytes()
        body = (FOLDER / "events.csv").read_bytes()
        certificate = rows((FOLDER / "certificate.csv").read_bytes(), "certificate.csv", CERT_FIELDS)[0]
        records = rows(body, "events.csv", EVENT_FIELDS)
        first, second = [i for i, row in enumerate(records) if row["event_type"] == "NONE"][:2]
        records[second] = records[first].copy()
        replaced = encode_csv(EVENT_FIELDS, records)
        forged = encode_csv(CERT_FIELDS, [dict(certificate, events_sha256=hashlib.sha256(replaced).hexdigest())])
        with self.assertRaisesRegex(ValueError, "ключ декларации"):
            certified_events(forged, universe, replaced)

    def test_24_missing_declarations_and_false_none(self):
        omissions = missing_declarations(FOLDER, self.witness, self.journal)
        self.assertEqual(len(omissions), 24)
        self.assertTrue(all(r["status"] == "STOP" and "UNKNOWN неполные декларации" in r["updated_digest_error"]
                            for r in omissions))
        self.assertEqual(sum(r["erroneous_none_changes_money"] for r in omissions), 2)
        buyer = next(r for r in omissions if r["security_id"] == BUYER)
        self.assertEqual(buyer["B_earned_open_nav_delta_micro"], 0)
        self.assertEqual(buyer["open_count_delta_per_model_if_none"], -1)
        seller = next(r for r in omissions if r["security_id"] == SELLER)
        self.assertEqual((seller["H_earned_open_nav_delta_micro"], seller["B_earned_open_nav_delta_micro"]),
                         (-3_910_000, -6_670_000))

    def test_erroneous_buyer_and_seller_accruals_across_ticks(self):
        totals, details, _ = tick_tables(self.tickets, self.quotes, self.income, self.price_count)
        self.assertEqual((len(totals), len(details)), (120, 360))
        one = {(r["model"], r["method"], r["tick"], r["security_id"]): r for r in details}
        buyer = one["H", "RESTATED", 0, BUYER]
        seller = one["H", "RESTATED", 0, SELLER]
        self.assertEqual((buyer["correct_earned_micro"], buyer["wrong_earned_micro"]), (0, 24_640_000))
        self.assertEqual((seller["correct_earned_micro"], seller["wrong_earned_micro"]), (3_910_000, 0))
        values = {(r["model"], r["method"], r["tick"]): r["error_earned_open_nav_micro"] for r in totals}
        for tick in range(20):
            self.assertEqual(values["B", "LOCKED", tick], 12_130_000)
        self.assertEqual([values["B", "RESTATED", tick] for tick in (0, 1, 3, 7)],
                         [12_130_000, -15_920_000, -9_250_000, 0])

    def test_common_mask_bounds_and_rank_counts(self):
        masks, bounds, orders = mask_tables(self.tickets, self.quotes, self.price_count)
        self.assertEqual(len(masks), 16)
        restated = {r["mask"]: r for r in masks if r["method"] == "RESTATED"}
        self.assertEqual(set(restated), {0, 1, 4, 5, 64, 65, 68, 69})
        for row in restated.values():
            self.assertEqual(row["represented_masks"], 65_536)
        for pair, lo, hi, max_mask in (("B-H", -12_010_000, 3_410_000, 68),
                                       ("H-M", 0, 1_650_000, 0),
                                       ("B-M", -12_010_000, 5_060_000, 68)):
            row = next(r for r in bounds if r["method"] == "RESTATED" and r["measure"] == "ERROR" and r["pair"] == pair)
            self.assertEqual((row["min_micro"], row["max_micro"], row["min_mask"], row["max_mask"]),
                             (lo, hi, 1, max_mask))
        self.assertEqual(sum(r["full_masks"] for r in orders if r["method"] == "RESTATED"), 524_288)
        self.assertEqual(restated[0]["wrong_order"], "H>M>B")
        self.assertEqual(restated[69]["wrong_order"], "B>H=M")


if __name__ == "__main__":
    unittest.main()
