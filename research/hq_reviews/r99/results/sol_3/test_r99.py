"""Авторские проверки долей, границы и разложения резерва"""

import csv
import hashlib
import io
import json
import re
import unittest
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from r99_compare import comparison, delay_intervals
from r99_release import InputIssue, release_rows, select_pairs, side_cost
from run import BASE, FIELDS, MANIFEST, R99, RELEASE_HEADERS, main, read_tables


ROOT = Path(__file__).resolve().parents[5]


def load_csv(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def find_row(rows, **keys):
    return next(row for row in rows if all(row[k] == v for k, v in keys.items()))


def input_with_blank_cash():
    inputs = {R99 / "shared" / f"{n}.csv": (ROOT / R99 / "shared" / f"{n}.csv").read_bytes() for n in FIELDS}
    file = R99 / "shared/packets.csv"
    reader = csv.DictReader(io.StringIO(inputs[file].decode("utf-8")))
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, reader.fieldnames, lineterminator="\n")
    writer.writeheader()
    for r in reader:
        if (r["year"], r["model"], r["month"]) == ("2019", "M", "4"):
            r["cash_micro"] = ""
        writer.writerow(r)
    inputs[file] = out.getvalue().encode("utf-8")
    inputs[MANIFEST] = "\n".join(f"{hashlib.sha256(v).hexdigest()}  {p}" for p, v in inputs.items()).encode("utf-8")

    class InputCopy:
        def __truediv__(self, path):
            body = inputs[path]
            return SimpleNamespace(read_bytes=lambda: body, read_text=lambda *, encoding: body.decode(encoding))

    return InputCopy()


def example(with_sale, unknown=False, settled=True):
    signal = "2021-01-29"
    packets = {
        1: {"signal": "2020-12-31", "execution": "2021-01-04", "end": signal, "month": 1,
            "cash_micro": 10_000_000, "reserve_micro": 0, "prior_status": "PASS",
            "sell_micro": 10_000_000 if with_sale else 0, "fees_micro": 3000 if with_sale else 0,
            "sale_status": ("CLEARED" if settled else "UNKNOWN") if with_sale else "NO_RECORDED_SALE",
            "first_zero": "2021-01-06" if with_sale and settled else ""},
        2: {"signal": signal, "execution": "2021-02-01", "end": "2021-02-26", "month": 2,
            "cash_micro": 4_000_000, "reserve_micro": 4_000_000, "prior_status": "PASS",
            "sell_micro": 0, "fees_micro": 0, "sale_status": "NO_RECORDED_SALE", "first_zero": ""},
    }
    sales = []
    if with_sale:
        sales.append({"status": "RECORDED", "filled": -1, "submitted": -1, "price_cents": 1000, "limit_cents": 1000})
    if unknown:
        sales.append({"status": "UNKNOWN", "filled": None, "submitted": -2, "price_cents": None, "limit_cents": 900})
    return list(release_rows("2021", (30, 30), {"FULL"}, "H", packets, {("H", 1): sales}, {}))


class ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.output = Path(cls.temp.name) / "normal"
        if main(ROOT, cls.output) != 0:
            raise AssertionError((cls.output / "summary.json").read_text())
        cls.summary = json.loads((cls.output / "summary.json").read_text(encoding="utf-8"))
        cls.releases = load_csv(cls.output / "release.csv")
        cls.comparisons = load_csv(cls.output / "comparison.csv")

    def test_depth_ladder_signed_fee_and_inclusive_last_share(self):
        # C=2500, D=50: два лота на уровень, пять акций по 2500,2500,2501,2501,2502
        self.assertEqual(side_cost(5, 2500, 2502, 50), (4 * 10_003, 2502))
        self.assertEqual(side_cost(-5, 2500, 2498, 50), (4 * 9997, 2498))
        with self.assertRaisesRegex(InputIssue, "LAST_SHARE_OUTSIDE_LIMIT"):
            side_cost(5, 2500, 2501, 50)
        with self.assertRaisesRegex(InputIssue, "NO_WHOLE_SHARE_ON_LEVEL"):
            side_cost(1, 2500, 2501, 24)

    def test_duplicate_named_coordinates_are_counted_once(self):
        band = [{"x_lo": 0, "x_hi": 29, "u": 30, "status": "FAIL", "y_min": None},
                {"x_lo": 30, "x_hi": 30, "u": 30, "status": "PASS", "y_min": 30}]
        labels = {n: {"x": 30, "y": 30} for n in ("EQUAL", "FULL")}
        pairs, named, issues = select_pairs("2021", band, labels)
        self.assertEqual(pairs, {(30, 30): {"PARETO", "EQUAL", "FULL"}})
        self.assertEqual(named, {"EQUAL": (30, 30), "FULL": (30, 30)})
        self.assertFalse(issues)

    def test_unknown_frontier_value_preserves_other_certified_pairs(self):
        bands = [{"u": 3, "x_lo": 0, "x_hi": 1, "status": "FAIL", "y_min": None},
                 {"u": 3, "x_lo": 2, "x_hi": 2, "status": "PASS", "y_min": None},
                 {"u": 3, "x_lo": 3, "x_hi": 3, "status": "PASS", "y_min": 2}]
        points = {"EQUAL": {"x": 2, "y": 2}, "FULL": {"x": 3, "y": 3}}
        pairs, named, issues = select_pairs("2021", bands, points)
        self.assertEqual(pairs, {(3, 2): {"PARETO"}, (3, 3): {"FULL"}})
        self.assertEqual(named, {"FULL": (3, 3)})
        self.assertEqual({i["status"] for i in issues}, {"UNKNOWN"})

    def test_absence_zero_slack_and_incomplete_base(self):
        a, b = example(with_sale=True, unknown=True)
        self.assertEqual((a["status"], a["proceeds_micro"], a["fraction"]), ("NO_BASE", None, None))
        self.assertEqual((b["status"], b["slack_micro"], b["proceeds_micro"], b["fraction"]),
                         ("OK", 0, 9_997_000, F(0)))
        self.assertEqual(b["coverage_incomplete"], 1)
        _, c = example(with_sale=False, unknown=True)
        self.assertEqual((c["status"], c["proceeds_micro"], c["fraction"]), ("UNKNOWN", None, None))
        _, d = example(with_sale=False)
        self.assertEqual((d["status"], d["proceeds_micro"], d["fraction"]), ("NO_BASE", 0, None))

    def test_settlement_unknown_leaves_dependent_amounts_unknown(self):
        _, b = example(with_sale=True, settled=False)
        self.assertEqual((b["status"], b["slack_micro"], b["proceeds_micro"], b["fraction"]),
                         ("UNKNOWN", None, None, None))
        self.assertEqual(b["past_buy_extra_micro"], 0)

    def test_blank_archived_cash_keeps_proceeds_and_other_books(self):
        with TemporaryDirectory() as name:
            out = Path(name)
            self.assertEqual(main(input_with_blank_cash(), out), 0)
            rows = load_csv(out / "release.csv")
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "UNKNOWN")
            self.assertEqual(len(rows), len(self.releases))
            key = dict(year="2019", x="2351", y="2351", model="M", month="4")
            a = find_row(rows, **key)
            b = find_row(self.releases, **key)
            self.assertEqual((a["status"], a["slack_micro"], a["fraction"]), ("UNKNOWN", "", ""))
            self.assertEqual(a["proceeds_micro"], b["proceeds_micro"])
            key["model"] = "B"
            self.assertEqual(find_row(rows, **key), find_row(self.releases, **key))

    def test_counts_keys_and_partial_2020_coverage(self):
        self.assertEqual(self.summary["base_commit"], BASE)
        r = self.summary["years"]
        self.assertEqual([x["computed_pairs"] for x in r], [264, 3, 421])
        self.assertEqual([x["incomplete_bases"] for x in r], [0, 9, 0])
        self.assertEqual(len(self.releases), 24768)
        self.assertEqual(len({tuple(z[k] for k in RELEASE_HEADERS[:5]) for z in self.releases}), 24768)
        a = find_row(self.releases, year="2020", x="2879", y="2879", model="B", month="6")
        self.assertEqual((a["status"], a["coverage_incomplete"], a["previous_unrecorded_sales"]), ("OK", "1", "1"))
        self.assertGreater(F(a["proceeds_micro"]), 0)

    def test_margin_decomposes_for_each_tested_pair(self):
        for r in self.comparisons:
            if r["status"] != "OK":
                continue
            components = sum(F(r[k]) for k in ("buy_component_micro", "older_sales_component_micro",
                                               "previous_sales_component_micro"))
            self.assertEqual(F(r["full_margin_micro"]) - F(r["equal_margin_micro"]), components)
            self.assertGreaterEqual(components, 0)
            if r["alpha"] == "1":
                self.assertEqual(F(r["previous_sales_component_micro"]), 0)
        self.assertEqual([(r["equal_deficits"], r["full_deficits"]) for r in self.summary["stress"]],
                         [(21, 21), (30, 30), (19, 19), (26, 26), (28, 28), (30, 30)])

    def test_exact_half_open_boundaries_and_extension(self):
        r = {"status": "OK", "alpha": F(1, 10), "equal_fraction": F(1, 4), "full_fraction": F(1, 2),
             "model": "H", "signal": "2021-01-29", "equal_proceeds_micro": 4000,
             "full_proceeds_micro": 4000, "equal_slack_micro": 1000, "buy_component_micro": 1000,
             "older_sales_component_micro": 0}
        intervals = delay_intervals([r], "2021")
        self.assertEqual([(x["alpha_lo_exclusive"], x["alpha_hi_inclusive"], x["rescued_signals"]) for x in intervals],
                         [(F(0), F(1, 4), 0), (F(1, 4), F(1, 2), 1), (F(1, 2), F(1), 0)])
        self.assertEqual(intervals[1]["buy_sufficient_at_right"], 1)
        self.assertEqual([x["extension_max"]["rescued_signals"] for x in self.summary["years"]], [7, 3, 9])
        for record in self.summary["years"]:
            peak = record["extension_max"]
            self.assertEqual(peak["rescued_signals"], sum(peak[name] for name in
                             ("buy_sufficient_at_right", "sale_sufficient_at_right", "either_at_right",
                              "joint_only_at_right")))

    def test_comparison_does_not_invent_proceeds_or_deficit(self):
        key = ("2021", "B", 2)
        side = {"status": "NO_BASE", "slack_micro": 0, "proceeds_micro": 0, "fraction": None,
                "signal": "2021-01-29", "coverage_incomplete": 0}
        comparison_rows = comparison({key: side}, {key: side})
        self.assertTrue(all(r["status"] == "NO_BASE" and r["equal_deficit"] is None for r in comparison_rows))

    def test_repeat_and_links(self):
        with TemporaryDirectory() as name:
            out = Path(name)
            self.assertEqual(main(ROOT, out), 0)
            for path in self.output.iterdir():
                self.assertEqual(path.read_bytes(), (out / path.name).read_bytes())
            with (out / "release.csv").open(newline="", encoding="utf-8") as f:
                self.assertEqual(tuple(next(csv.reader(f)))[:len(RELEASE_HEADERS)], RELEASE_HEADERS)
            for link in re.findall(r"\[[^]]+\]\(([^)]+)\)", (out / "section.md").read_text(encoding="utf-8")):
                self.assertTrue((out / link).is_file(), link)
