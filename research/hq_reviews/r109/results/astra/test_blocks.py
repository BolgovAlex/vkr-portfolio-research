"""Проверки на искусственных примерах и разрешенных таблицах R109"""

import csv
from decimal import Decimal
from fractions import Fraction as F
import importlib.util
from itertools import product
from math import prod
from pathlib import Path
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
stats = run.load("blocks")


def direct_draw(nav, offset=0, base=True):
    # Проверить все пары, затем выбрать самое раннее дно и самый ранний пик
    gain, low, high = min((F(nav[t], nav[s]), t, s) for t in range(1, len(nav))
                          for s in range(0 if base else 1, t + 1))
    return 1 - gain, offset + high - 1, offset + low - 1


def direct_mean(losses, size=5):
    return sum(sorted(losses)[-size:], F()) / size


def direction(a, b: int | F = 0):
    return 1 if a > b else -1 if a < b else 0


class ArithmeticTests(unittest.TestCase):
    def test_base_first_drop_and_ties(self):
        points = [100, 80, 90, 100, 80]
        self.assertEqual(stats.drawdown(points), (F(1, 5), -1, 0))
        self.assertEqual(stats.drawdown(points, 12, False), (F(1, 5), 14, 15))
        self.assertEqual(stats.drawdown([100, 80, 85], 12), (F(1, 5), 11, 12))
        self.assertEqual(stats.drawdown([100, 80, 85], 12, False), (0, 12, 12))
        self.assertEqual(stats.drawdown([90, 120, 120, 60]), (F(1, 2), 0, 2))
        self.assertEqual(stats.drawdown([90, 90, 90]), (0, -1, 0))

    def test_spanning_drawdown_and_adjacent_values(self):
        values = [10, 15, 12, 9, 11]
        parts = stats.split(values, 2)
        self.assertEqual(parts[0].end, parts[1].start)
        self.assertEqual([b.draw.depth for b in parts], [F(1, 5), F(1, 4)])
        self.assertEqual(stats.drawdown(values), (F(2, 5), 0, 2))
        self.assertEqual(prod(b.factor for b in parts), F(11, 10))

    def test_missing_and_invalid(self):
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            stats.split([3, 4, 5, 6], 2)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            stats.drawdown([100, None, 100])
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            stats.compare([1] * 50, [1] * 49)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            stats.drawdown([100, 0, 100])
        with self.assertRaisesRegex(ValueError, "^STOP"):
            stats.compare([1] * 50, [1] * 49 + [0])

    def test_tied_cutoff_and_negative_tail(self):
        loss = [5, 3, 7, 3, 3, 3, 2, 1]
        top = stats.tail(loss)
        self.assertEqual(top.indices, (2, 0, 1, 3, 4))
        self.assertEqual((top.mean, top.next_loss), (F(21, 5), 3))
        self.assertEqual(top.excluding(loss, 4), top.mean)
        self.assertEqual(top.excluding(loss, 2), F(17, 5))
        self.assertEqual(stats.tail([-1, -2, -3, -4, -5, -6]).mean, -3)
        self.assertEqual(stats.tail(list(range(1, 51))).next_loss, 45)

    def test_zero_and_change_to_zero(self):
        p, deletion = stats.compare([1] * 50, [1] * 50)
        for label in ("log", "gap", "paired"):
            self.assertEqual(p[label + "_sign"], 0)
            self.assertEqual(p[label + "_changes"], ())
        self.assertTrue(all(d["paired_tail"] == 0 for d in deletion))
        p, _ = stats.compare([2, 1, 1], [1, 1, 1], 1)
        self.assertEqual(p["log_changes"], (0,))
        p, _ = stats.compare([2, F(1, 2), 1], [1, 1, 1], 1)
        self.assertEqual(p["log_changes"], (0, 1))
        self.assertEqual(p["log_sign"], 0)
        self.assertEqual(p["mean_log_gap"], Decimal(0))

    def test_all_short_pairs(self):
        grid = (F(3, 4), F(1), F(5, 4))
        for vector in product(grid, repeat=6):
            a, b = vector[:3], vector[3:]
            p, deletions = stats.compare(a, b, 1)
            for i, record in enumerate([*deletions, p]):
                indices = [j for j in range(3) if j != i]
                x, y = [1 - a[j] for j in indices], [1 - b[j] for j in indices]
                gap = max(x) - max(y)
                paired = max(u - v for u, v in zip(x, y))
                self.assertEqual(record["tail_gap"], gap)
                self.assertEqual(record["paired_tail"], paired)
                self.assertGreaterEqual(paired, gap)
                self.assertEqual(record["log_sign"],
                                 direction(prod(a[j] for j in indices), prod(b[j] for j in indices)))


class DataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blocks, cls.paths, cls.pairs, cls.omitted = run.calculate(ROOT)
        cls.factors = {}
        for b in cls.blocks:
            cls.factors.setdefault((b["model"], b["budget"]), []).append(F(b["nav_end"], b["nav_start"]))

    def test_endpoints_and_pairwise_drawdown(self):
        self.assertEqual(len(self.blocks), 750)
        self.assertEqual(len(self.paths), 15)
        index = {(b["model"], b["budget"], b["block"]): b for b in self.blocks}
        self.assertEqual(len(index), 750)
        for filename in ("ledger.csv", "previous.csv"):
            source = {}
            with (ROOT / run.REVIEW / "shared" / filename).open(encoding="utf-8") as file:
                for r in csv.DictReader(file):
                    key = (r["model"], r.get("budget", "PREVIOUS"))
                    source.setdefault(key, {})[int(r["step"])] = (int(r["nav"]), int(r["nav_after"]))
            for key, records in source.items():
                base = 100_000_000_000
                for j in range(50):
                    row = index[key[0], key[1], j]
                    segment = [records[i] for i in range(12 * j, 12 * j + 12)]
                    nav = [base] + [v for _, v in segment]
                    self.assertEqual(nav[:-1], [v for v, _ in segment])
                    self.assertEqual((row["nav_start"], row["nav_end"]), (base, nav[-1]))
                    self.assertEqual((row["drawdown"], row["peak_step"], row["trough_step"]),
                                     direct_draw(nav, 12 * j))
                    self.assertEqual(row["drawdown_no_base"], direct_draw(nav, 12 * j, False)[0])
                    base = nav[-1]
                self.assertEqual(prod(self.factors[key]), F(base, 100_000_000_000))

    def test_full_periods(self):
        for p in self.paths:
            loss = [1 - f for f in self.factors[p["model"], p["budget"]]]
            self.assertEqual(p["loss_p90"], sorted(loss)[44])
            self.assertEqual(p["tail_loss"], direct_mean(loss))
            self.assertEqual(p["negative_share"], F(sum(v > 0 for v in loss), 50))
            self.assertGreaterEqual(p["path_drawdown"], p["max_block_drawdown"])
        self.assertEqual(sum(p["base_changes"] for p in self.paths), 100)

    def test_resort_after_every_paired_omission(self):
        self.assertEqual(len(self.pairs), 27)
        self.assertEqual(len(self.omitted), 1350)
        self.assertEqual(len({(p["left"], p["left_budget"], p["right"], p["right_budget"])
                              for p in self.pairs}), 27)
        for p in [*self.pairs, *self.omitted]:
            omitted = p.get("omitted")
            a, b = [[x for j, x in enumerate(self.factors[p[s], p[s + "_budget"]]) if j != omitted]
                    for s in ("left", "right")]
            first = direct_mean([1 - x for x in a])
            second = direct_mean([1 - x for x in b])
            lag = direct_mean([v - u for u, v in zip(a, b, strict=True)])
            self.assertEqual(p["tail_gap"], first - second)
            self.assertEqual(p["paired_tail"], lag)
            self.assertEqual(p["log_sign"], direction(prod(a), prod(b)))
            self.assertEqual(p["gap_sign"], direction(first, second))
            self.assertEqual(p["paired_sign"], direction(lag))

    def test_observed_exceptions_and_examples(self):
        info = run.summary(self.blocks, self.paths, self.pairs, self.omitted)
        pair = info["all_pairs"]
        self.assertEqual(pair["opposite_signs"], 7)
        self.assertEqual([pair[s]["changed_deletions"] for s in ("log", "gap", "paired")], [7, 12, 0])
        self.assertEqual(info["lower_log_than_previous"], 12)
        witnesses = run.contributions(self.blocks, self.pairs)
        self.assertEqual(len(witnesses), 135)
        self.assertEqual(sum(w["both_gained"] for w in witnesses), 78)
        by_key = {(p["left"], p["left_budget"], p["right"], p["right_budget"]): p for p in self.pairs}
        self.assertEqual(by_key["B", "ALL", "H", "ALL"]["log_changes"], (1, 7, 20))
        self.assertEqual(by_key["B", "2", "M", "2"]["gap_changes"], (9, 23, 32, 39))


if __name__ == "__main__":
    unittest.main()
