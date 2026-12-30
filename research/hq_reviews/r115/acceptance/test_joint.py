from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import TestCase

spec = spec_from_file_location("joint115", Path(__file__).with_name("joint.py"))
m = module_from_spec(spec)
spec.loader.exec_module(m)


class Joint(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groups, cls.links = m.registry()

    def rows(self, issue):
        (rows,) = [v for v in self.groups.values() if v[0]["issue"] == issue]
        return rows

    def test_record_date(self):
        rows = self.rows("CMX-200703")
        row = rows[0]
        key = row["event_id"]
        for q, march21 in ((1, 0), (0, 1), (1, 1), (None, 1), (1, None)):
            state = m.position(row, q)
            args = {
                "stage": "AFTER",
                "eligible": True,
                "record_stage": "AFTER",
                "record_quantity": march21,
                "record_eligible": True,
            }
            first = m.apply(state, rows, **args)["state"]
            self.assertEqual(state, m.position(row, q))
            self.assertIsNone(first["free_cash"])
            item = first["rights"].get(key, {})
            self.assertEqual("exchange" in item, q == 1)
            self.assertEqual("special" in item, march21 == 1)
            if q == 1:
                self.assertEqual(item["exchange"]["shares"], Fraction(167, 100))
                self.assertIsNone(item["exchange"]["exchange_cash"])
            if march21 == 1:
                self.assertEqual(item["special"]["cash"], Fraction(15, 2))
            self.assertEqual(m.apply(first, rows, **args)["state"], first)

    def test_unocal(self):
        rows = self.groups[m.astra.UNOCAL]
        state = m.position(rows[0], 1)
        res = m.apply(state, rows, stage="AFTER", eligible=True)
        self.assertEqual((res["action"], res["state"]["old"]), ("PENDING", 1))
        known = m.apply(
            res["state"],
            rows,
            stage="AFTER",
            eligible=True,
            branch="valid_cash_election",
        )
        self.assertEqual(known["action"], "REPLACE")
        right = known["state"]["rights"][m.astra.UNOCAL]["exchange"]
        self.assertEqual(
            (right["exchange_cash"], right["shares"]),
            (Fraction("29.755634"), Fraction("0.58582169")),
        )
        late = m.apply(
            known["state"],
            rows,
            stage="AFTER",
            eligible=True,
            branch="valid_stock_election",
        )
        self.assertEqual(late["reason"], "LATE_BRANCH_CONFLICT")
        self.assertEqual(late["state"], known["state"])

    def test_no_proration(self):
        rows = self.groups[m.astra.SEARS]
        result = m.conditional(rows, 1)
        self.assertFalse(result["complete"])
        self.assertEqual(result["pairs"]["valid_stock_election"], (None, None))
        with self.assertRaises(ValueError):
            m.conditional(rows[:-1], 1)

    def test_corrupt_set(self):
        rows = self.groups[m.astra.SEARS]
        for extra in (rows[:1], self.groups[m.astra.UNOCAL]):
            with self.assertRaises(ValueError):
                m.apply(m.position(rows[0], 1), rows + extra, stage="AFTER")
        with self.assertRaises(ValueError):
            m.apply(m.position(self.groups[m.astra.UNOCAL][0], 1), rows, stage="AFTER")

    def test_venue(self):
        for issue in ("MIR-201012", "WAMUQ-201203", "MTLQQ-201103"):
            rows = self.rows(issue)
            value = m.apply(m.position(rows[0], 1), rows, stage="AFTER", eligible=True)
            self.assertEqual(value["action"], "PENDING")
            self.assertEqual(value["state"]["old"], 1)
            self.assertEqual(value["state"]["rights"], {})

    def test_future_observation(self):
        row = self.rows("MIR-201012")[0]
        dates, cutoffs, otc, funds = self.links[row["event_id"]]
        earlier = [r for r in otc if r["date"] <= row["gap"]]
        self.assertLess(len(earlier), len(otc))
        self.assertEqual(
            m.at_gap(row, (dates, cutoffs, earlier, funds)),
            m.at_gap(row, (dates, cutoffs, otc, funds)),
        )

    def test_intraday(self):
        row = self.rows("CBE-201211")[0]
        links = self.links[row["event_id"]]
        stage, when = m.at_gap(row, links)
        self.assertEqual((stage, when["mark_kind"]), ("UNORDERED", "fund_valuation"))
        self.assertIsNone(when["inactive_from"])
        self.assertEqual(
            m.market.timeline(row, *links, "2012-12-03")["economic_from"], "2012-12-03"
        )

    def test_unknown_owner(self):
        for packet in self.groups.values():
            state = m.position(packet[0], 1)
            value = m.apply(state, packet, stage="AFTER")
            self.assertEqual(value["action"], "PENDING")
            self.assertEqual(value["state"]["old"], 1)
            self.assertFalse(value["state"]["seen"])
            self.assertIsNone(value["state"]["free_cash"])

    def test_late_record(self):
        rows = self.rows("CMX-200703")
        key = rows[0]["event_id"]
        args = {
            "stage": "AFTER",
            "eligible": True,
            "record_stage": "AFTER",
            "record_quantity": 1,
        }
        first = m.apply(m.position(rows[0], 1), rows, **args)
        self.assertEqual(first["action"], "REPLACE")
        self.assertEqual(first["record_decision"]["action"], "PENDING")
        self.assertEqual(first["record_decision"]["reason"], "RECORD_RIGHT_UNCONFIRMED")
        self.assertNotIn("special", first["state"]["rights"][key])
        late = m.apply(first["state"], rows, record_eligible=True, **args)
        self.assertEqual(late["action"], "ALREADY")
        self.assertEqual(late["record_decision"]["action"], "ACCRUE")
        self.assertEqual(
            late["state"]["rights"][key]["special"]["cash"], Fraction(15, 2)
        )
        again = m.apply(late["state"], rows, record_eligible=True, **args)
        self.assertEqual(again["action"], "ALREADY")
        self.assertEqual(again["record_decision"]["action"], "ALREADY")
        self.assertEqual(again["state"], late["state"])

    def test_no_packet(self):
        rows = self.rows("TWX-200101")
        state = m.position(rows[0], 1)
        for missing in ([], None, [{}]):
            with self.assertRaises(ValueError):
                m.apply(state, missing, stage="AFTER")
        self.assertIsNone(m.apply(state, rows, stage="AFTER")["record_decision"])

    def test_bad_field_type(self):
        rows = self.rows("CMX-200703")
        state = m.position(rows[0], 1)
        with self.assertRaises(ValueError):
            m.apply(state, rows, stage="AFTER", branch=[])
        for field in ("record", "special", "branch"):
            with self.assertRaises(ValueError):
                m.apply(state, [{**rows[0], field: []}], stage="AFTER")
