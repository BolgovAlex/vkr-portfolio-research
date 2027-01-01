from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict
from functools import lru_cache
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from api import desk, feed
from app import main, render
from run import diagnostics


CASES = {s.name: s for s in feed.cases()}


@lru_cache
def reference(s):
    return feed.reference(s)


class TestRoles:
    """Малые функции для проверки порядка вызовов до общей сборки"""

    def __init__(self):
        self.events = []

    def choose(self, s):
        self.events.append(("choose", s.name))
        packet = reference(s)
        return dict(status="PLAN", q=packet.q) if packet else dict(status="EMPTY", q=None)

    def markowitz(self, s):
        self.events.append(("m", s.name))
        packet = reference(s)
        return dict(status="PLAN", q=packet.q) if packet else dict(status="EMPTY", q=None)

    def release(self, s, p, sold):
        self.events.append(("release", s.name))
        if sold is None:
            return dict(status="UNKNOWN", buy=feed.ZERO, max_bp=10)
        complete = sold == p.sell
        return dict(status="RELEASE" if complete else "WAIT", buy=p.buy if complete else feed.ZERO, max_bp=10)

    def advance(self, s, p, sold, bought):
        self.events.append(("advance", s.name))
        q = tuple(w - a + b for w, a, b in zip(s.qty, sold, bought, strict=True))
        actual = feed.order(s, q)
        price, dividend, h, b = feed.following(s)
        paid = s.pending + s.rights
        rights = feed.value(dividend, q)
        book = feed.Book(s.name + "-next", price, q, actual.free + actual.credit + paid, 0, rights, h, b)
        ledger = dict(
            debit=actual.debit, credit=actual.credit, free=actual.free, fee=actual.fee,
            slip=actual.slip, paid=paid, new_rights=rights, nav_after=actual.nav, next_nav=book.nav,
        )
        return book, ledger

    @property
    def bindings(self):
        return {key: getattr(self, key) for key in ("choose", "markowitz", "release", "advance")}


class DeskTest(unittest.TestCase):
    def test_orders_then_execution_then_two_next_choices(self):
        roles = TestRoles()
        result = desk(CASES["rotate"], "full", **roles.bindings)
        self.assertEqual(result["status"], "RELEASE")
        self.assertEqual(result["next_book"]["qty"], feed.FRONT)
        self.assertEqual(result["fills"]["bought"], result["orders"]["buy"])
        self.assertEqual(result["ledger"]["fee"], 5_710_070_000)
        self.assertEqual(result["ledger"]["slip"], 5_710_000_000)
        self.assertEqual(roles.events, [
            ("choose", "rotate"), ("m", "rotate"), ("release", "rotate"), ("advance", "rotate"),
            ("choose", "rotate-next"), ("m", "rotate-next"),
        ])

    def test_incomplete_sale_blocks_buys_and_carries_actual_holdings(self):
        book, roles = CASES["rotate"], TestRoles()
        packet = reference(book)
        sold, _ = feed.fills(packet, "short_sale")
        with patch.object(feed, "fills", return_value=(sold, packet.buy)):
            result = desk(book, "short_sale", **roles.bindings)
        self.assertEqual(result["status"], "WAIT")
        self.assertEqual(result["fills"]["bought"], feed.ZERO)
        self.assertEqual(result["next_book"]["qty"], (1, 0, 0, 2, 2, 1, 0, 1, 0))
        self.assertEqual(result["ledger"]["debit"], 0)
        self.assertEqual(result["ledger"]["free"], book.cash)

    def test_partial_buy_keeps_confirmed_sales(self):
        result = desk(CASES["rotate"], "short_buy", **TestRoles().bindings)
        self.assertEqual(result["status"], "RELEASE")
        self.assertEqual(result["fills"]["sold"], result["orders"]["sell"])
        self.assertEqual(sum(result["orders"]["buy"]) - sum(result["fills"]["bought"]), 1)

    def test_refusal_and_unavailable_variant_do_not_open_following(self):
        roles = TestRoles()
        for status in ("CONFLICT", "EMPTY"):
            with patch.object(feed, "following", side_effect=AssertionError("Следующий сигнал закрыт")):
                args = dict(roles.bindings, choose=lambda _s, status=status: dict(status=status, q=None))
                result = desk(CASES["rotate"], "full", **args)
            self.assertEqual(result["status"], status)
            for key in ("orders", "ledger", "next_book", "next_choice", "next_m"):
                self.assertIsNone(result[key])
        self.assertEqual(desk(CASES["start"], "short_sale", **roles.bindings)["status"], "SKIP")
        self.assertFalse(any(action == "advance" for action, _ in roles.events))

    def test_unknown_confirmation_preserves_orders_without_posting(self):
        roles = TestRoles()
        with patch.object(feed, "fills", return_value=(None, feed.ZERO)):
            result = desk(CASES["rotate"], "full", **roles.bindings)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNotNone(result["orders"])
        self.assertIsNone(result["next_book"])
        self.assertNotIn(("advance", "rotate"), roles.events)

    def test_second_plan_stop_keeps_already_posted_book(self):
        roles = TestRoles()

        def choose(s):
            if s.name == "rotate-next":
                raise ValueError("STOP размер перебора")
            return roles.choose(s)

        result = desk(CASES["rotate"], "full", **dict(roles.bindings, choose=choose))
        self.assertEqual(result["status"], "RELEASE")
        self.assertEqual(result["next_choice"]["status"], "STOP")
        self.assertEqual(result["next_book"]["name"], "rotate-next")


class AppTest(unittest.TestCase):
    def test_json_round_trip_and_refusal_to_overwrite(self):
        with TemporaryDirectory() as folder:
            book = Path(folder) / "next.json"
            args = ["--case", "rotate", "--variant", "short_sale", "--save", str(book), "--json"]
            buf = StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main(args, roles=TestRoles().bindings), 0)
            first = json.loads(buf.getvalue())
            self.assertEqual(json.loads(book.read_text()), first["next_book"])

            buf = StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main(["--load", str(book), "--json"], roles=TestRoles().bindings), 0)
            self.assertEqual(json.loads(buf.getvalue())["next_book"]["name"], "rotate-next-next")
            content = book.read_bytes()
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(main(args, roles=TestRoles().bindings), 1)
            self.assertEqual(book.read_bytes(), content)

    def test_missing_fields_or_marks_are_unknown_before_planning(self):
        missing_cash = asdict(CASES["rotate"])
        del missing_cash["cash"]
        missing_price = asdict(CASES["rotate"])
        missing_price["price"] = (None, *missing_price["price"][1:])
        for payload in (missing_cash, missing_price):
            with TemporaryDirectory() as folder:
                book = Path(folder) / "in.json"
                book.write_text(json.dumps(payload))
                buf, roles = StringIO(), TestRoles()
                with redirect_stdout(buf):
                    self.assertEqual(main(["--load", str(book), "--json"], roles=roles.bindings), 1)
                self.assertEqual(json.loads(buf.getvalue())["status"], "UNKNOWN")
                self.assertEqual(roles.events, [])

    def test_human_view_explains_wait_and_next_signal(self):
        book = CASES["rotate"]
        result = desk(book, "short_sale", **TestRoles().bindings)
        text = render(book, "short_sale", result)
        for word in ("WAIT", "покупки заблокированы", "Продано", "0,10%", "новые права", "rotate-next", "Марковиц"):
            self.assertIn(word, text)


class ReferenceTest(unittest.TestCase):
    def test_reference_decomposes_difference_to_the_accounting_unit(self):
        result = diagnostics(CASES["rotate"])
        trade = result["variants"]["short_sale"]
        self.assertEqual(trade["difference"], dict(nav=6_702_430_000, fee=3_352_430_000, slip=3_350_000_000))
        self.assertEqual((sum(trade["sold"]), sum(trade["bought"]), sum(trade["buy_left"])), (5, 0, 6))


if __name__ == "__main__":
    unittest.main()
