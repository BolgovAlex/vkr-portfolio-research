import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from analysis import compare, key, pair, version_rank
from run import HUB, _matched, read_csv, run


ROOT = Path(__file__).resolve().parents[5]
DATE = "2021-08-31"


def message(kind, line, **fields):
    return {"date": DATE, "symbol": "TEST", "schema": "pillar", "kind": kind, "venue": "NYSE",
            "primary": "NYSE" if kind == "cons" else "", "suffix": "", "network": "", "time": "_16:15:12.000",
            "sequence": "_10.1", "last": "100.000000", "volume": "100" if kind == "cons" else "25", "prior": "",
            "line": str(line), "row_sha256": "a" * 64, **fields}


class PairTests(unittest.TestCase):
    def test_time_sequence_integer_parts_and_line_rank_versions(self):
        rows = [message("cons", 100, time="_15:40:00", sequence="_90.1"), message("cons", 1, sequence="_10.9"),
                message("cons", 2, sequence="_10.10"), message("cons", 3, sequence="_10.10"), message("part", 4)]
        result = pair(list(reversed(rows)))
        assert result.con is not None and result.part is not None
        self.assertEqual((result.con["line"], result.part["line"], result.price_usd), ("3", "4", "100.000000"))
        self.assertEqual([result.versions[x]["version_iteration"] for x in ("100", "1", "2", "3")], [1, 2, 3, 4])
        self.assertEqual(result.versions["2"]["version_status"], "SUPERSEDED")
        newer, older = version_rank(rows[2]), version_rank(rows[1])
        assert newer is not None and older is not None
        self.assertGreater(newer, older)

    def test_latest_venue_change_keeps_rejection(self):
        initial = message("cons", 1)
        changed = message("cons", 2, time="_20:00:00", primary="ARCA")
        result = pair([initial, changed, message("part", 3)])
        assert result.con is not None
        self.assertEqual((result.reason, result.price_usd, result.con["line"]), ("LATEST_PRIMARY_VENUE_NOT_CONFIRMED", "", "2"))
        result = pair([message("cons", 1), message("part", 2), message("part", 3, venue="ARCA", time="_20:00:00")])
        assert result.part is not None
        self.assertEqual((result.reason, result.part["line"]), ("LATEST_PARTICIPANT_NOT_NYSE", "3"))

    def test_empty_suffix_and_current_suffix_must_agree(self):
        con = message("cons", 1, suffix="___")
        part = message("part", 2, suffix="")
        self.assertEqual(pair([con, part]).price_usd, "100.000000")
        xd = message("part", 3, suffix="XD", time="_20:00:00")
        self.assertEqual(pair([con, xd]).reason, "SUFFIX_MISMATCH")
        self.assertEqual(pair([con, part, xd]).reason, "LATER_MESSAGE_USES_DIFFERENT_SUFFIX")
        self.assertEqual(pair([con, part, xd, message("cons", 4, suffix="XD")]).reason, "MULTIPLE_COMMON_SUFFIXES")

    def test_prior_close_and_absent_stream_stay_unusable(self):
        result = pair([message("cons", 1), message("cons", 2, prior="SET", time="_20:00:00"), message("part", 3)])
        assert result.con is not None
        self.assertEqual((result.reason, result.con["line"], result.price_usd), ("PRIOR_CLOSE_PRESENT", "2", ""))
        self.assertEqual(pair([message("cons", 1)]).reason, "MISSING_CONSOLIDATED_OR_PARTICIPANT")
        self.assertEqual(pair([]).reason, "NO_EXACT_SYMBOL_IN_CTA_PROJECTION")
        self.assertEqual(pair([message("cons", 1), message("part", 2, sequence="___")]).reason, "VERSION_ORDER_UNKNOWN")

    def test_legacy_and_transition_use_separate_venue_rules(self):
        con = message("cons", 1, schema="legacy", network="A", venue="Q", primary="___", suffix="XD")
        part = message("part", 2, schema="legacy", network="A", venue="N", suffix="XD")
        eligible = pair([con, part])
        self.assertEqual((eligible.price_usd, eligible.venue_evidence), ("100.000000", "LEGACY_NYSE_PARTICIPANT_ONLY"))
        self.assertEqual(pair([dict(con, network="B"), dict(part, network="B")]).reason, "NO_ELIGIBLE_SCHEMA_ROUTE")
        self.assertEqual(pair([dict(con, suffix="A"), dict(part, suffix="A")]).reason, "NO_ELIGIBLE_SCHEMA_ROUTE")
        self.assertEqual(pair([dict(con, schema="transition"), dict(part, schema="transition")]).reason,
                         "LATEST_PRIMARY_VENUE_NOT_CONFIRMED")
        accepted = pair([dict(con, schema="transition", primary="N"), dict(part, schema="transition", venue="NYSE")])
        self.assertEqual((accepted.price_usd, accepted.venue_evidence), ("100.000000", "NYSE_PRIMARY_AND_PARTICIPANT"))

    def test_price_and_volume_conditions_apply_to_latest_messages(self):
        for replacement, expected in (({"last": "0.000000"}, "LATEST_PRICE_ABSENT_OR_NONPOSITIVE"),
                                      ({"volume": "0"}, "LATEST_VOLUME_ABSENT_OR_NONPOSITIVE"),
                                      ({"last": "100.000001"}, "CONSOLIDATED_AND_PARTICIPANT_PRICES_DIFFER"),
                                      ({"volume": "101"}, "PARTICIPANT_VOLUME_EXCEEDS_CONSOLIDATED")):
            with self.subTest(replacement=replacement):
                got = pair([message("cons", 1), message("part", 2), message("part", 3, time="_20:00:00", **replacement)])
                assert got.part is not None
                self.assertEqual((got.price_usd, got.reason, got.part["line"]), ("", expected, "3"))

    def test_fraction_of_cent_exact_and_cent_inclusive(self):
        matched = pair([message("cons", 1, last="100.004900"), message("part", 2, last="100.0049")])
        self.assertEqual(matched.price_usd, "100.004900")
        self.assertEqual(compare(10000, matched.price_usd), ("WITHIN_CENT", Fraction(-49, 10000), Fraction(-490000, 1000049)))
        self.assertEqual(compare(10000, "99.990000")[0], "WITHIN_CENT")
        self.assertEqual(compare(10000, "99.989999")[0], "CONFLICT")
        self.assertEqual(compare(10000, "100.000000"), ("EXACT", Fraction(0), Fraction(0)))
        self.assertEqual(compare(10000, ""), ("UNKNOWN", None, None))

    def test_scope_and_read_status_override_price_agreement(self):
        reference = (10000, "CANDIDATE", "UNKNOWN")
        row = {"year": "2021", "signal": "2021-07-30", "date": DATE, "security_id": "TEST.ID", "focus": "1"}
        comparison = pair([message("cons", 1), message("part", 2)])
        unknown = _matched(row, {"status": "UNKNOWN", "symbol": "TEST"}, {"status": "PASS"}, comparison, reference, False)
        self.assertEqual((unknown["comparison"], unknown["bucket"], unknown["comparison_usd"]), ("UNKNOWN", "NO_LINK", ""))
        no_link = _matched(row, {"status": "SIGNAL_ONLY", "symbol": "TEST"}, {"status": "PASS"}, comparison, reference, True)
        self.assertEqual((no_link["reason"], no_link["comparison_usd"]), ("AMBIGUOUS_DATED_SYMBOL_LINK", ""))
        stopped = _matched(row, {"status": "SIGNAL_ONLY", "symbol": "TEST"}, {"status": "HEADER_OR_SCHEMA"}, comparison, reference, False)
        self.assertEqual((stopped["comparison"], stopped["reason"], stopped["comparison_usd"], stopped["con_line"]),
                         ("STOP", "HEADER_OR_SCHEMA", "", ""))


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.work.cleanup)
        cls.output = Path(cls.work.name) / "out"
        status = run(ROOT, cls.output)
        cls.report = json.loads((cls.output / "summary.json").read_bytes())
        if status != "OK":
            raise AssertionError(cls.report)

    def test_frozen_denominators_all_statuses_and_row_ids(self):
        rows = read_csv(self.output / "match.csv")
        self.assertEqual(len(rows), 307)
        self.assertEqual([key(row) for row in rows], sorted({key(row) for row in rows}))
        self.assertEqual(list(rows[0])[4:11], ["symbol", "focus", "comparison_usd", "comparison", "con_line", "part_line", "reason"])
        statuses = self.report["cohorts"]
        self.assertEqual(statuses["focus"]["buckets"], {"EXACT": 7, "WITHIN_CENT": 0, "CONFLICT": 0,
                                                         "NO_LINK": 0, "STOP": 13, "OTHER_UNKNOWN": 0})
        self.assertEqual(statuses["control"]["buckets"], {"EXACT": 88, "WITHIN_CENT": 0, "CONFLICT": 0,
                                                           "NO_LINK": 0, "STOP": 181, "OTHER_UNKNOWN": 18})
        self.assertEqual({row["comparison_usd"] for row in rows if row["comparison"] in ("STOP", "UNKNOWN")}, {""})
        evidence = next(row for row in rows if row["date"] == "2019-05-31" and row["symbol"] == "NEE")
        self.assertEqual((evidence["con_line"], evidence["part_line"], evidence["comparison_usd"], evidence["s04_minus_cta_bp"]),
                         ("134029", "134039", "198.210000", "0.000000"))

    def test_all_760_messages_and_12_file_stops_are_retained(self):
        files = read_csv(self.output / "files.csv")
        stops = [row for row in files if row["status"] == "STOP"]
        self.assertEqual((len(files), len(stops), sum(int(row["focus_keys"]) for row in stops)), (19, 12, 13))
        self.assertTrue(all(row["reason"] == "HEADER_OR_SCHEMA" and row["schema"] == "UNKNOWN" for row in stops))
        versions = read_csv(self.output / "versions.csv")
        self.assertEqual(len(versions), 760)
        self.assertEqual(sum(row["version_iteration"] == "4" for row in versions), 190)
        self.assertTrue(all(row["stream_suffix_messages"] == "4" for row in versions))
        self.assertEqual(len(read_csv(self.output / "unconfirmed.csv")), 212)
        self.assertEqual(self.report["files"]["stopped_by_year"], {"2019": 3, "2021": 9})

    def test_invalid_manifest_is_published_as_stop_without_comparison(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            manifest = root / HUB / "r87/sol_4.sha256"
            manifest.parent.mkdir(parents=True)
            manifest.write_bytes(b"incorrect manifest\n")
            target = root / "out"
            status = run(root, target)
            issue = json.loads((target / "summary.json").read_bytes())
            self.assertEqual((status, issue["reason"], [p.name for p in target.iterdir()]), ("STOP", "MANIFEST_CHANGED", ["summary.json"]))


if __name__ == "__main__":
    unittest.main()
