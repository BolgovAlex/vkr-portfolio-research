"""Проверки доступности на двух датах и подсчетов TEST"""

from collections import Counter
from fractions import Fraction as F
import importlib.util
import inspect
from pathlib import Path
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
sample = run.load("samples").sample


def no_access(*args):
    raise AssertionError(args)


def one(key, t):
    return 1


class InterfaceTests(unittest.TestCase):
    def test_signature_and_exact_boundaries(self):
        self.assertEqual(list(inspect.signature(sample).parameters),
                         ["key", "t", "h", "asof", "member", "ret"])
        calls = []

        def member(k, t):
            self.assertEqual((k, t), ("A", 3))
            return 1

        def ret(k, end, u):
            calls.append((k, end, u))
            return {(1, 3): F(-1), (2, 3): F(0), (3, 3): F(1, 3), (4, 9): F(0)}[end, u]

        history, label = sample("A", 3, 3, 9, member, ret)
        self.assertEqual(history, (F(-1), F(0), F(1, 3)))
        self.assertIs(type(history), tuple)
        self.assertTrue(all(type(x) is F for x in (*history, label)))
        self.assertEqual(label, F(0))
        self.assertEqual(calls, [("A", 1, 3), ("A", 2, 3), ("A", 3, 3), ("A", 4, 9)])

    def test_unavailable_label_no_lookahead(self):
        for t in (1, 599):
            def ret(key, end, u):
                self.assertEqual((end, u), (t, t))
                return F(0)
            self.assertEqual(sample("A", t, 1, t, one, ret), ((F(0),), None))

        def missing(key, end, u):
            return {(41, 42): F(4), (42, 42): F(-1), (43, 43): None}[end, u]

        self.assertEqual(sample("A", 42, 2, 43, one, missing), ((F(4), F(-1)), None))

    def test_no_holes_or_unnecessary_access(self):
        self.assertIsNone(sample("A", 1, 2, 40, no_access, no_access))
        for flag in (None, 0):
            self.assertIsNone(sample("A", 7, 3, 20, lambda *_: flag, no_access))

        def gap(key, end, u):
            self.assertLessEqual(end, 7)
            self.assertEqual(u, 7)
            return None if end == 6 else F(0)

        self.assertIsNone(sample("A", 7, 3, 20, one, gap))

    def test_structural_errors_are_not_unknown_values(self):
        for t, h, u in ((-1, 1, 0), (0, 0, 0), (2, 1, 1), (600, 1, 600),
                        (1, False, 2), (1, 1.0, 1), (True, 1, 1), (1, 1, True)):
            with self.assertRaises(ValueError):
                sample("A", t, h, u, one, no_access)
        for flag in (True, False, 2, -1, 1.0):
            with self.assertRaises(ValueError):
                sample("A", 2, 2, 2, lambda *_: flag, no_access)
        for v in (0, False, 0.0, "-1"):
            with self.assertRaises(ValueError):
                sample("A", 2, 2, 2, one, lambda *_: v)
            with self.assertRaises(ValueError):
                sample("A", 1, 1, 2, one, lambda k, e, u: F(1) if e == 1 else v)

    def test_disappearing_label_keeps_feature(self):
        versions = {(1, 1): F(2), (2, 2): F(-1), (2, 3): None}
        ret = lambda i, e, u: versions[e, u]
        self.assertEqual(sample("Z", 1, 1, 2, one, ret), ((F(2),), F(-1)))
        self.assertEqual(sample("Z", 1, 1, 3, one, ret), ((F(2),), None))


class TapeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run.verify(ROOT)
        cls.tape = run.Tape(ROOT)
        cls.frozen = {}
        cls.counts = {}
        cls.width = {}
        for h in run.HORIZONS:
            f, c = run.freeze(cls.tape, sample, h)
            cls.frozen[h] = f
            cls.width[h] = run.windows(cls.tape, f, h)
            run.labels(cls.tape, f, c, h)
            cls.counts[h] = c

    def test_physical_prefix(self):
        # В урезанных словарях нет ни одного сообщения после u
        for u in (120, 122, 302):
            members = {(k, t): v for (k, t), v in self.tape.members.items() if t < u}
            versions = {(k, e, a): v for (k, e, a), v in self.tape.versions.items() if a <= u}

            class Prefix:
                @staticmethod
                def ret(i, e, a):
                    if a > u or e > a:
                        raise AssertionError((e, a))
                    return versions[i, e, min(a, e + 2)]

            frozen = {}
            for t in range(u - 60, u):
                rows = {}
                for key in self.tape.keys:
                    pair = sample(key, t, 60, u, lambda i, s: members[i, s], Prefix.ret)
                    expected = sample(key, t, 60, u, self.tape.member, self.tape.ret)
                    self.assertEqual(pair, expected)
                    if pair is not None:
                        rows[key] = pair[0]
                self.assertEqual(rows, self.frozen[60][t])
                frozen[t] = rows
            self.assertEqual(run.windows(Prefix, frozen, 60, [u]), [self.width[60][u]])

    def test_delay_revision_absence_and_total_loss(self):
        def read(i, t, u):
            return sample(i, t, 60, u, self.tape.member, self.tape.ret)
        before, after = read("X11", 118, 119), read("X11", 118, 120)
        self.assertEqual(before[0], after[0])
        self.assertEqual(before[0][-1], F(18, 5429))
        self.assertEqual((before[1], after[1]), (F(18, 5447), F(-69, 5534)))
        self.assertEqual(read("X11", 117, 120)[1], F(105, 5429))
        self.assertEqual(read("X11", 120, 120)[0][-3], F(105, 5429))
        self.assertIsNone(read("X00", 299, 301)[1])
        self.assertEqual(read("X00", 299, 302)[1], F(7, 50))
        self.assertIsNone(read("X10", 121, 122)[1])
        self.assertEqual(read("X10", 121, 123)[1], F(37, 5287))
        self.assertIsNone(read("X10", 122, 599))
        self.assertIsNone(read("X04", 115, 599)[1])
        self.assertEqual(read("X15", 398, 399)[1], F(-1))

    def test_panel_by_direct_availability(self):
        for h in run.HORIZONS:
            for t, row in enumerate(self.counts[h]):
                members = {i for i in self.tape.keys if self.tape.members[i, t] == 1}
                ready = {i for i in members if t >= h and all(
                    self.tape.versions[i, e, min(t, e + 2)] is not None for e in range(t-h+1, t+1))}
                self.assertEqual((row["eligible"], row["features"]), (len(members), len(ready)))
                for j in (1, 2, 3):
                    count = None if t+j > 599 else sum(
                        self.tape.versions[i, t+1, t+j] is not None for i in ready)
                    self.assertEqual(row[f"known{j}"], count)
                final = sum(self.tape.versions[i, t+1, min(599, t+3)] is not None
                            for i in ready) if t < 599 else 0
                self.assertEqual(row["final_known"], final)

    def test_all_window_counts_and_series(self):
        for h, least in ((12, 11), (36, 11), (60, 10)):
            for u, row in enumerate(self.width[h]):
                observed = Counter(t for t in range(max(u-60, 0), u) for i in self.frozen[h][t]
                                   if self.tape.ret(i, t+1, u) is not None)
                self.assertEqual((row["months"], row["rows"]), (len(observed), sum(observed.values())))
                if u < h+60:
                    self.assertIsNone(row["full60"])
                    self.assertEqual(row["status"], "INCOMPLETE")
                    continue
                names = [i for i in self.tape.keys if all(
                    i in self.frozen[h][t] and self.tape.ret(i, t+1, u) is not None
                    for t in range(u-60, u))]
                self.assertEqual(row["keys"], names)
                self.assertEqual(row["full60"], len(names))
            report = run.report_window(self.width[h])
            self.assertEqual(report["min_full"], least)
            self.assertEqual(report["first_ready"], h+60)
            self.assertEqual(report["longest_ranges"], [[h+60, 599]])
            self.assertEqual(report["always_full"], ["X01", "X03", "X11", "X12"])

    def test_counterfactuals_leave_signal_history_unchanged(self):
        retro = run.load("retrospect")
        frozen = self.frozen[60]
        original = {t: dict(v) for t, v in frozen.items()}
        effects, changes, rows = retro.diagnose(self.tape, frozen, 60, 599, sample,
                                               run.windows, run.report_window)
        self.assertEqual(original, frozen)
        self.assertEqual([(r["added"], r["lost"], r["ready8"]) for r in effects],
                         [(24, 0, 480), (0, 2027, 310), (65, 2027, 354)])
        self.assertEqual(rows[122]["LAST_FILTER_full60"], 7)
        self.assertEqual(self.width[60][122]["full60"], 13)
        case = next(c for c in changes if (c["t"], c["key"]) == (118, "X11"))
        self.assertEqual(case["delta"], F(105 - 18, 5429 * 60))
        self.assertEqual(effects[1]["common_shift"], 0)


if __name__ == "__main__":
    unittest.main()
