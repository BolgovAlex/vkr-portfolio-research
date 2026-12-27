"""Авторские проверки без обращения к рыночным счетам"""

import importlib.util
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction as Q
from itertools import product
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import run
from adapter import START, process, tail

W = (1, 4, 4)
USD = 1_000_000


def probability(flags):
    return Q(sum(w for w, flag in zip(W, flags, strict=True) if flag), 9)


class Contract(unittest.TestCase):
    def test_import_and_pure_call(self):
        spec = importlib.util.spec_from_file_location("isolated_astra", HERE / "adapter.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        request = run.request(run.CAPITAL)
        original = deepcopy(request)
        cwd = Path.cwd()
        with patch("builtins.open", side_effect=AssertionError), patch("io.open", side_effect=AssertionError):
            spec.loader.exec_module(module)
            answer = module.process(request)
        self.assertEqual(Path.cwd(), cwd)
        self.assertEqual(original, request)
        self.assertEqual(answer, json.loads(json.dumps(answer)))
        request["outcomes"].reverse()
        self.assertEqual(module.process(request), answer)
        self.assertEqual(answer["status"], "OK")

    def test_bad_requests(self):
        q = run.request(run.CAPITAL)
        rows = q["outcomes"]
        invalid = [None, [], {}, dict(q, op="other"), dict(q, regime=None),
                   dict(q, outcomes=rows[:-1]), dict(q, outcomes=rows+[rows[0]]),
                   dict(q, outcomes=[rows[1], *rows[1:]]), dict(q, outcomes=[None]*9),
                   dict(q, outcomes=[{"model": "H", "regime": 0}, *rows[1:]])]
        for field, errors in (("model", ("b", None, [], False)), ("regime", (False, 1.0, -1, 3, "1")),
                              ("terminal_micro", (False, True, 2.0, "0", [], {}))):
            for bad in errors:
                invalid.append(dict(q, outcomes=[{**rows[0], field: bad}, *rows[1:]]))
        for bad in invalid:
            r = process(bad)
            self.assertEqual(r["status"], "STOP")
            self.assertTrue(r["reason"])

    def test_all_512_masks(self):
        for bits in product((False, True), repeat=9):
            q = run.request(run.CAPITAL)
            for row, hide in zip(q["outcomes"], bits):
                if hide:
                    row["terminal_micro"] = None
            answer = process(q)
            self.assertEqual(answer["status"], "UNKNOWN" if any(bits) else "OK")
            if any(bits):
                self.assertTrue(answer["reason"])
            worst = {}
            for i, model in enumerate(("H", "B", "M")):
                missing = bits[3*i:3*i+3]
                u = probability(missing)
                book = answer["books"][model]
                self.assertEqual(book["unknown_mass"], str(u))
                values = run.CAPITAL[model]
                worst[model] = None if u else START-min(values)
                self.assertEqual(book["var95_micro"], worst[model])
                self.assertEqual(book["es95_micro"], worst[model])
                for name, below in (("p10", 90_000), ("p25", 75_000)):
                    limits = [str(probability((choice if hide else v < below*USD)
                                              for hide, v in zip(missing, values)))
                              for choice in (False, True)]
                    self.assertEqual(book[name], limits)
            for pair in ("B-M", "B-H", "H-M"):
                x, y = (worst[m] for m in pair.split("-"))
                delta = None if x is None or y is None else x-y
                self.assertEqual(answer["pairs"][pair], dict(delta_var95_micro=delta, delta_es95_micro=delta))

    def test_exact_thresholds_and_micro(self):
        for field, value in (("p10", 90_000), ("p25", 75_000)):
            values = tuple(value * USD + offset for offset in (-1, 0, 1))
            book = process(run.request({**run.CAPITAL, "H": values}))["books"]["H"]
            self.assertEqual(book[field], ["1/9", "1/9"])
        rows = {r["missing012"]: r for r in run.risks() if r["case"] == "strict"}
        self.assertEqual(len(rows), 8)
        self.assertEqual((rows["000"]["p10_low"], rows["000"]["p25_high"]), ("5/9", "1/9"))
        self.assertEqual((rows["111"]["p10_low"], rows["111"]["p25_high"]), ("0", "1"))

    def test_known_zero_signed_and_gains(self):
        c = dict(H=(0, 0, 0), B=(-1, 0, START), M=(START+2, START+1, 2**60))
        result = process(run.request(c))
        self.assertEqual(result["status"], "OK")
        self.assertEqual([result["books"][m]["var95_micro"] for m in "HBM"], [START, START+1, -1])
        self.assertEqual(result["pairs"]["B-M"]["delta_es95_micro"], START+2)


class RiskMath(unittest.TestCase):
    def test_discrete_tail_against_nine_tickets(self):
        for losses in product((-10, 0, 10, 20), repeat=3):
            tickets = sorted(x for x, w in zip(losses, W) for _ in range(w))
            self.assertEqual(tail(losses), (tickets[8], tickets[8]))

    def test_left_quantile_and_tied_cut(self):
        self.assertEqual(tail((0, 9), (Q(19, 20), Q(1, 20))), (0, 9))
        # В верхних пяти сотых одна приходится на 30, остальные четыре на 10
        result = tail((30, 10, 10, 0), tuple(Q(x, 100) for x in (1, 3, 5, 91)))
        self.assertEqual(result, (10, 14))
        with self.assertRaises(ValueError):
            tail((0, 1), (Q(1, 4), Q(1, 4)))

    def test_atom_split(self):
        rows = run.tail_shares()
        for model in "HBM":
            group = [r for r in rows if r["model"] == model]
            self.assertEqual(sum(r["used_mass"] for r in group), Q(1, 20))
            self.assertEqual(sum(r["es_contribution_micro"] for r in group), group[0]["var95_micro"])
        self.assertEqual([x["used_mass"] for x in rows if x["model"] == "H"], [0, Q(1, 40), Q(1, 40)])

    def test_log_domain_and_weights(self):
        self.assertEqual(run.log_growth((None, START, START)), ("UNKNOWN", None, None))
        for x in (0, -1):
            self.assertEqual(run.log_growth((START, x, START)), ("STOP", None, None))
        self.assertEqual(run.log_growth((START, START*2, START//2)), ("OK", 1, "0.00000000000000"))
        self.assertEqual(run.log_growth((2*START, START, START))[1], 2)
        self.assertEqual(run.log_growth((START, START, 2*START))[1], 16)

    def test_rank_inversion_and_shared_tails(self):
        bm, bh, hm = [r for r in run.pairs() if r["status"] == "OK"]
        self.assertEqual((bm["delta_var95_micro"], bm["var95_gap_micro"], bm["p_lag_low"]),
                         (-5_000*USD, 10_000*USD, Q(8, 9)))
        self.assertEqual((bh["delta_es95_micro"], bh["es95_gap_micro"]), (0, 25_000*USD))
        self.assertEqual(hm["var95_gap_micro"], 45_000*USD)

    def test_all_pair_witnesses(self):
        rows = run.pairs()
        self.assertEqual(len({(r["pair"], r["missing_left"], r["missing_right"]) for r in rows}), 192)
        for row in rows + run.boundary_examples():
            for side in ("low", "high"):
                fills = [tuple(map(int, s.split("/"))) for s in row[f"witness_{side}_xy_micro"].split("|")]
                self.assertEqual(probability(x < y for x, y in fills), row["p_lag_"+side])
                for dim, key in enumerate(("left_micro_012", "right_micro_012")):
                    for observed, pair in zip(row[key].split("|"), fills, strict=True):
                        if observed != "?":
                            self.assertEqual(int(observed), pair[dim])
                        if row["floor_micro"] is not None:
                            self.assertGreaterEqual(pair[dim], row["floor_micro"])
                        if row["ceiling_micro"] is not None:
                            self.assertLessEqual(pair[dim], row["ceiling_micro"])
            if row["case"] == "rank":
                self.assertEqual(row["p_lag_high"]-row["p_lag_low"], row["unknown_pair_mass"])
                self.assertEqual(row["var95_gap_micro"] is None, bool(row["unknown_pair_mass"]))
        self.assertEqual([r["p_lag_high"] for r in run.boundary_examples()], [1, Q(8, 9), Q(4, 9)])

    def test_bounded_support_bruteforce(self):
        for x, y in product((None, 0, 1, 2), repeat=2):
            possible = [int(a < b) for a, b in product(range(3), repeat=2)
                        if (x is None or x == a) and (y is None or y == b)]
            self.assertEqual(run.lag_bounds((x,)*3, (y,)*3, 0, 2)[0], [min(possible), max(possible)])
        self.assertEqual(run.lag_bounds((None,)*3, (None,)*3, 1, 1)[0], [0, 0])
        with self.assertRaises(ValueError):
            run.lag_bounds((-1,)*3, (None,)*3, 0)


class IndexOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = run.inputs(ROOT)
        cls.dates, cls.flags = run.calendar(run.read(src / "layout/windows.csv"),
                                            run.read(src / "layout/sessions.csv"))
        cls.rows = run.read(src / "factors/scale.csv")

    def test_exact_peaks_against_all_ordered_dates(self):
        paths = run.levels(self.rows, self.dates, self.flags)
        stats, _ = run.indices(paths, self.dates)
        self.assertEqual(len(self.dates), 253)
        self.assertEqual(len(self.flags), 24)
        for path, row in zip(paths, stats, strict=True):
            worst = max(1 - y/x for i, x in enumerate(path) for y in path[i:])
            self.assertEqual(row["mdd"], worst)
            self.assertEqual(row["hidden"], worst - max(0, 1-path[-1]))
        self.assertEqual([(r["peak_t"], r["trough_t"]) for r in stats], [(0, 224), (81, 189), (62, 105)])
        self.assertEqual(stats[2]["first_recovery"], "2020-08-14")
        ten, quarter = run.index_weights(stats)
        self.assertEqual((ten["endpoint_floor"], ten["mdd"]), (Q(1, 9), Q(5, 9)))
        self.assertEqual(quarter["mdd"], Q(1, 9))

    def test_flat_equal_peak_and_unrecovered(self):
        self.assertEqual(run.drawdowns([Q(1)]*3)[1:], (0, 0, 0))
        self.assertEqual(run.drawdowns(list(map(Q, (1, 3, 3, 1, 1, 3))))[1:], (1, 3, 5))
        self.assertEqual(run.drawdowns([Q(3), Q(1)])[1:], (0, 1, None))
        with self.assertRaises(ValueError):
            run.drawdowns([Q(1), Q(0)])

    def test_missing_and_conflicting_rows(self):
        for field, value in (("t", "1"), ("date", "2019-12-30"), ("regime", "2"),
                             ("mass", "4/9"), ("donor_level", "0"), ("donor_level", "2"),
                             ("signal", "0"), ("next_close", "1")):
            with self.assertRaises(ValueError):
                run.levels([{**self.rows[0], field: value}, *self.rows[1:]], self.dates, self.flags)
        with self.assertRaises(ValueError):
            run.levels(self.rows[:-1], self.dates, self.flags)

    def test_index_does_not_use_scale_as_level(self):
        columns = "regime mass t date donor_level signal next_close".split()
        thin = [{k: row[k] for k in columns} for row in self.rows]
        self.assertEqual(run.levels(self.rows, self.dates, self.flags), run.levels(thin, self.dates, self.flags))

    def test_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            run.main(ROOT, out)
            for record in (out / "sha256.txt").read_text().splitlines():
                digest, name = record.split("  ")
                self.assertEqual(run.digest(out / name), digest)
            self.assertEqual(len(run.read(out / "risk.csv")), 32)
            self.assertEqual(len(run.read(out / "pairs.csv")), 192)
            self.assertIn("figure.svg", (out / "section.md").read_text())
            lines = ElementTree.parse(out / "figure.svg").findall(".//{*}polyline")
            self.assertEqual([len(x.attrib["points"].split()) for x in lines], [253]*6)
            ok = json.loads((out / "example.json").read_text())
            unknown, stop = json.loads((out / "exceptions.json").read_text())
            for example, status in zip((ok, unknown, stop), ("OK", "UNKNOWN", "STOP")):
                self.assertEqual(process(example["request"]), example["response"])
                self.assertEqual(example["response"]["status"], status)
            with self.assertRaises(FileExistsError):
                run.main(ROOT, out)


if __name__ == "__main__":
    unittest.main()
