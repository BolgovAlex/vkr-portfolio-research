"""Авторские проверки контракта, причинной отсечки и опыта R110."""

import csv
import gzip
from importlib.util import module_from_spec, spec_from_file_location
import inspect
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]


def load_run():
    spec = spec_from_file_location("r110_run", ROLE / "run.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load_run()
versions = run.load("versions")
inputs = run.load("inputs")
inspector = run.load("inspect_step")
diagnostics = run.load("diagnostics")


def quote(month, published=None, rev=1, key="X00", ticker="SYM00", price=100, eligible=1):
    return dict(kind="Q", key=key, month=month, published=month if published is None else published,
                rev=rev, ticker=ticker, eligible=eligible, price=price,
                mode=None, num=None, den=None, cash=None, complete=None)


def event(month, published, rev=1, num=1, den=1, cash=0, complete=1):
    return dict(kind="E", key="X00", month=month, published=published, rev=rev, ticker=None,
                eligible=None, price=None, mode="LIVE", num=num, den=den, cash=cash, complete=complete)


class VersionTests(unittest.TestCase):
    def test_api_names(self):
        for function, names in (
            (versions.build, ("rows",)),
            (versions.pick, ("book", "kind", "key", "month", "asof")),
            (versions.pair, ("book", "key", "end", "asof")),
        ):
            self.assertTupleEqual(tuple(inspect.signature(function).parameters), names)

    def test_order_and_whole_record_replacement(self):
        q0 = quote(4, price=105)
        q1 = quote(4, 6, 2, ticker="NEW00", price=None, eligible=0)
        e0 = event(5, 5, num=2, cash=9, complete=0)
        e1 = event(5, 7, rev=2, num=1, den=2, cash=0, complete=1)
        q2 = quote(5, 6, price=0, eligible=0)
        rows = [e1, q0, q2, e0, q1]
        a = versions.build(rows)
        b = versions.build(reversed(rows))
        self.assertEqual(a, b)
        self.assertEqual(versions.pair(a, "X00", 5, 5), (q0, None, e0))
        self.assertEqual(versions.pair(a, "X00", 5, 6), (q1, q2, e0))
        self.assertEqual(versions.pair(a, "X00", 5, 7), (q1, q2, e1))
        self.assertEqual(versions.published_versions(a, "Q", "X00", 4, 6), (q0, q1))

    def test_missing_month_and_delayed_event(self):
        q = quote(0)
        late = event(1, 3)
        calendar = versions.build([late, q, quote(599, 600, price=-3), quote(1, price=-1)])
        self.assertEqual(versions.pair(calendar, "X00", 1, 0), (None, None, None))
        self.assertEqual(versions.pick(calendar, "Q", "X00", 0, 0), q)
        self.assertIsNone(versions.pick(calendar, "Q", "X00", 1, 0))
        self.assertIsNone(versions.pick(calendar, "Q", "X00", 2, 599))
        self.assertIsNone(versions.pick(calendar, "Q", "X00", 599, 599))
        self.assertIsNone(versions.pair(calendar, "X00", 1, 2)[2])
        self.assertEqual(versions.pair(calendar, "X00", 1, 3)[2], late)
        self.assertEqual(versions.pair(calendar, "X00", 1, 3)[1]["price"], -1)

    def test_does_not_mutate_passed_records(self):
        row = quote(4)
        original = dict(row)
        book = versions.build(iter([row]))
        row["price"] = -1
        found = versions.pick(book, "Q", "X00", 4, 4)
        self.assertEqual(found, original)
        found["price"] = 0
        self.assertEqual(versions.pick(book, "Q", "X00", 4, 4), original)

    def test_duplicate_revision(self):
        q = quote(4)
        for row in (dict(q), quote(4, 6, 1, price=200)):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "STOP .*/duplicate"):
                versions.build([q, row])

    def test_inconsistent_revision_or_publication(self):
        probes = (
            ([quote(4, 3)], "published"),
            ([quote(4, 6, 2)], "missing_rev"),
            ([quote(4), quote(4, 6, 3)], "missing_rev"),
            ([quote(4, 6, 1), quote(4, 6, 2)], "publication_order"),
            ([quote(4, 6, 1), quote(4, 5, 2)], "publication_order"),
        )
        for rows, reason in probes:
            with self.subTest(reason=reason, rows=rows), self.assertRaisesRegex(ValueError, f"STOP .*/{reason}"):
                versions.build(rows)

    def test_date_types_and_identity(self):
        for args in (("X00", 0, 0), ("X00", 600, 599), ("X24", 1, 1),
                     ("X00", 1, True), ("X00", True, 1), ("X00", 1, 1.0)):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "^STOP "):
                versions.pair({}, *args)
        for row in (quote(-1), quote(0, published=True), quote(0, rev=True), quote(0, price=True),
                    quote(0, key="SYM00"), dict(quote(0), cash=0)):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "^STOP "):
                versions.build([row])

    def test_alias_is_not_identity(self):
        left = quote(1, key="X13", ticker="SAME")
        right = quote(2, key="X18", ticker="SAME")
        book = versions.build([right, left])
        self.assertEqual(versions.pair(book, "X13", 2, 2), (left, None, None))
        self.assertEqual(versions.pair(book, "X18", 2, 2), (None, right, None))
        rows, evidence = diagnostics.ticker_joins({(2, 2): {"X13": (left, None), "X18": (None, right)}})
        self.assertEqual(rows[0]["stable_pairs"], 0)
        self.assertEqual(rows[0]["false_ticker_pairs"], 1)
        self.assertEqual(evidence["false"]["right"]["key"], "X18")

    def test_future_payload_is_not_interpreted_in_cut(self):
        rows = [quote(1), dict(quote(2), price="AFTER_CUT")]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "tape.csv.gz"
            with gzip.open(path, "wt", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=inputs.TAPE_FIELDS)
                writer.writeheader()
                writer.writerows(rows)
            self.assertEqual(inputs.tape(path, 1), [rows[0]])
            with self.assertRaisesRegex(ValueError, "STOP tape/3/price"):
                inputs.tape(path, 2)


class PublishedChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.summary, cls.views = run.calculate(REPO)

    def test_complete_reference_and_cutoff(self):
        self.assertEqual(self.summary["checks"], {"physical_prefix": 456, "reference": 43056, "reversed": 43056})
        self.assertEqual(self.summary["tape"], dict(asof=599, published=22353, quotes=11184, events=11169, revisions=18))
        self.assertEqual(self.summary["market_admission"], "STOP")
        self.assertEqual(self.summary["market_result"], "UNKNOWN")
        cuts = self.tables["cuts"]
        self.assertEqual([row["asof"] for row in cuts], list(range(600)))
        self.assertEqual(tuple(cuts[0]), ("asof", "published", "quotes", "events", "revisions"))
        self.assertTrue(all(row["published"] == row["quotes"] + row["events"] for row in cuts))
        self.assertEqual([row["removed_rows"] for row in self.tables["prefix_check"]], [11095, 11059, 11023, 10987, 0])

    def test_time_and_identity_effect(self):
        self.assertEqual(self.summary["undated_triples"], [
            dict(lag=0, checked=14376, different=45), dict(lag=1, checked=14352, different=30),
            dict(lag=2, checked=14328, different=0),
        ])
        first = self.summary["first_undated_difference"]
        self.assertEqual((first["key"], first["asof"], first["end"], first["part"]), ("X09", 6, 6, "event"))
        self.assertEqual((first["selected"]["published"], first["selected"]["cash"]), (6, 0))
        self.assertEqual((first["undated"]["published"], first["undated"]["cash"]), (8, 117))
        self.assertEqual(sum(row["lost_rename"] for row in self.tables["ticker"]), 6)
        self.assertEqual(sum(row["false_ticker_pairs"] for row in self.tables["ticker"]), 0)
        self.assertEqual(self.summary["ticker_collisions"]["groups"], 0)
        left, right = self.tables["ticker_anchors"]
        self.assertEqual((left["key"], left["lost_if_original_only"]), ("X03", 289))
        self.assertEqual((right["key"], right["lost_if_original_only"]), ("X18", 400))
        reuse, = self.tables["ticker_reuse"]
        self.assertEqual((reuse["ticker"], reuse["left_key"], reuse["right_key"], reuse["gap"]),
                         ("SYM13", "X13", "X18", 19))

    def test_x00_completion_and_visibility(self):
        pre, first, incomplete, complete, terminal = self.views
        self.assertEqual([view["asof"] for view in self.views], [299, 300, 301, 302, 599])
        self.assertTrue(all(pre[field]["selected"] is None for field in ("left", "right", "event")))
        self.assertEqual(pre["left"]["visible"][0]["published"], 299)
        self.assertEqual(incomplete["left"]["selected"]["price"], 10000)
        self.assertEqual(incomplete["right"]["selected"]["price"], 5500)
        self.assertEqual(first["event"], incomplete["event"])
        self.assertEqual([row["published"] for row in incomplete["event"]["visible"]], [300])
        self.assertEqual(incomplete["event"]["selected"]["complete"], 0)
        self.assertEqual([row["published"] for row in complete["event"]["visible"]], [300, 302])
        self.assertEqual(complete["event"]["selected"]["complete"], 1)
        self.assertEqual(terminal["end"], 599)

    def test_cli_matches_after_future_is_physically_removed(self):
        command = [sys.executable, "-I", "-B", str(ROLE / "inspect_step.py"), "--key", "X00",
                   "--end", "300", "--asof", "301"]
        path = run.TASK / "shared/tape.csv.gz"
        rows = inputs.tape(REPO / path)
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / path
            dest.parent.mkdir(parents=True)
            run.truncate(dest, rows, 301, inputs.TAPE_FIELDS)
            for option in ([], ["--json"]):
                full = subprocess.check_output(command + option, cwd=REPO, text=True)
                prefix = subprocess.check_output(command + option, cwd=temp, text=True)
                self.assertEqual(full, prefix)
                if option:
                    self.assertEqual(json.loads(full), self.views[2])
                else:
                    self.assertNotIn("публикация 302", full)
                    self.assertIn("полнота 0", full)


if __name__ == "__main__":
    unittest.main()
