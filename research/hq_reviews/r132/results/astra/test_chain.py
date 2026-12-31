import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r132 import feed
from r132.results.astra import api, chain, metrics

DATES = ("2000-01-31", "2000-02-29", "2000-03-31")
KEYS = tuple("TEST" + str(i) for i in range(8))


def inputs():
    job = dict(day=DATES[0], end=DATES[1], keys=KEYS, links={}, ready=True,
               history=[[i/1_000]*8 for i in range(40)])
    x = feed.equal(8, (0.0,)*8, 0.0)
    order = dict(x=x, nav=chain.START, turnover=sum(x), fee=feed.FEE*sum(x),
                 prior="STRICT", exit=0., gap=0.)
    return job, dict.fromkeys(feed.BOOKS, order), feed.historical(job)


def answer(i, r):
    return dict(start=DATES[i], day=DATES[i+1],
                rows={k:dict(values=dict(snapshot=r)) for k in KEYS})


def stub(matrix, c, e, criterion):
    return dict(x=(.05,)*8, iterations=1, gap=1e-8)


class Chain(unittest.TestCase):
    def test_control_no_optimization(self):
        def forbidden(*args):
            raise AssertionError
        run = chain.traverse([inputs()], iter([answer(0, 0.)]), DATES[:2],
                             alternative=False, solver=forbidden)
        self.assertEqual(sum(run.budget.by_book.values()), 0)
        self.assertFalse(run.stops())
        self.assertLess(run.books["E"].nav, chain.START)
        self.assertEqual(metrics.control_rows(metrics.endpoints(run))[0]["nav"], "UNKNOWN")

    def test_removed_future(self):
        def observed(r):
            events = []

            def record(matrix, c, e, criterion):
                events.append((matrix.tolist(), c, e, criterion))
                return stub(matrix, c, e, criterion)

            def outcomes():
                self.assertEqual([x[-1] for x in events], ["LOG", "LOG", "MV"])
                yield answer(0, r)

            job, orders, nodes = inputs()
            run = chain.traverse([(job, orders, nodes)], outcomes(), DATES[:2],
                                 alternative=True, solver=record)
            self.assertFalse(run.stops())
            fixed = job["ready"], job["keys"], nodes.tolist(), events
            return fixed, run

        original, known = observed(.2)
        removed, missing = observed(None)
        self.assertEqual(original, removed)
        self.assertEqual(known.books["H"].rows[0]["invested"], missing.books["H"].rows[0]["invested"])
        self.assertEqual(missing.books["H"].status, "FLAT")
        self.assertEqual(known.books["H"].status, "STRICT")
        self.assertGreater(known.books["H"].nav, missing.books["H"].nav)

    def test_state_and_exit(self):
        first = inputs()
        seen = []

        def observe(matrix, c, e, criterion):
            seen.append((c, e))
            return stub(matrix, c, e, criterion)

        j, orders, nodes = inputs()
        j.update(day=DATES[1], end=DATES[2], links={KEYS[i]:KEYS[i] for i in range(4)})
        # Вторая точка E преднамеренно содержит несогласованный вход
        run = chain.traverse([first, (j, orders, nodes)], iter([answer(0,.1), answer(1,0.)]),
                             DATES, alternative=True, solver=observe)
        self.assertEqual([s["book"] for s in run.stops()], ["E"])
        w = .055 / (1 - .4*feed.FEE + .04)
        self.assertAlmostEqual(seen[3][0][0], w)
        self.assertAlmostEqual(seen[3][1], 4*w)
        self.assertEqual(seen[3][0][5], 0.)
        self.assertEqual(len(run.books["M"].rows), 2)

    def test_all_cash_and_zero_missing(self):
        acc = chain.Account(positions={"OLD":.5})
        acc.close(dict(keys=(), links={}, ready=False), (), (), {})
        self.assertAlmostEqual(acc.nav, chain.START*(1 - .5*feed.FEE))
        acc.close(dict(keys=("TEST",), links={}), (0.,), (None,), {})
        self.assertEqual(acc.status, "STRICT")

    def test_local_stop_and_budget(self):
        def broken(matrix, c, e, criterion):
            if criterion == "MV":
                raise chain.SolveError("GAP_ABOVE_TOLERANCE", gap=1.1e-7)
            return stub(matrix, c, e, criterion)

        run = chain.traverse([inputs()], iter([answer(0, -.2)]), DATES[:2],
                             alternative=True, solver=broken)
        self.assertEqual(run.stops()[0]["gap"], 1.1e-7)
        self.assertEqual(len(run.books["M"].rows), 0)
        self.assertEqual(run.books["H"].status, "STRICT")
        self.assertEqual(sum(run.budget.by_book.values()), 3)
        run.budget.by_book["M"] = 235
        with self.assertRaises(RuntimeError):
            run.budget.use("M")

    def test_order_and_drawdown(self):
        self.assertEqual([metrics.sign(x) for x in [-.00011, -.0001, .0001, .00011]], [-1,0,0,1])
        run = chain.traverse([inputs()], iter([answer(0,-.5)]), DATES[:2],
                             alternative=True, solver=stub)
        stats = metrics.facts("B", run.books["B"].rows)
        self.assertAlmostEqual(float(stats["drawdown"]), .2 + .4*feed.FEE)
        self.assertEqual(stats["first_difference"], DATES[0])
        self.assertEqual(stats["changed"], 8)

    def test_opposite_signs_and_incomplete_pair(self):
        base, alt = chain.Run(), chain.Run()
        day = chain.ENDPOINTS[0]
        for run in (base, alt):
            for book in feed.BOOKS:
                run.books[book].rows = [dict(end=day, status="STRICT", nav=100.)]
        base.books["B"].rows[0]["nav"] = 101.
        alt.books["B"].rows[0]["nav"] = 99.
        table = metrics.pair_table(base, alt)
        self.assertEqual(table[0]["first_reversal"], day)
        self.assertEqual(table[0]["reversed"], 1)
        self.assertEqual(table[1]["reversed"], 0)
        self.assertEqual(table[6]["effect_bp"], "UNKNOWN")
        self.assertEqual(table[6]["stops"], 1)

    def test_date_mismatch(self):
        with self.assertRaises(ValueError):
            chain.traverse([inputs()], iter([answer(1, 0.)]), DATES[:2], alternative=True, solver=stub)
