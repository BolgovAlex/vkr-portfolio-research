"""Границы цены, цена без наблюдения и передача закрепленных лимитов"""

import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pricing
import run
import source

ROOT = Path(__file__).resolve().parents[5]


class PricingTests(unittest.TestCase):
    def test_rounding_touch_and_one_cent_each_side(self):
        buy = pricing.limit_cents('BUY', 101)
        sell = pricing.limit_cents('SELL', 101)
        self.assertEqual((buy, sell), (106, 96))
        for side, limit, expected in (('BUY', buy, ('PASS', 'PASS', 'FAIL')),
                                      ('SELL', sell, ('FAIL', 'PASS', 'PASS'))):
            band = pricing.common_band([(side, limit)])
            self.assertEqual(tuple(band.evaluate(x) for x in (limit - 1, limit, limit + 1)), expected)
            self.assertEqual(band.evaluate(None), 'UNKNOWN')
            for invalid in (0, True, 96.5, '96'):
                with self.assertRaises(ValueError):
                    band.evaluate(invalid)

    def test_opposite_sides_and_exact_intersection(self):
        band = pricing.common_band([('SELL', 95), ('SELL', 96), ('BUY', 107), ('BUY', 106)])
        self.assertEqual((band.lower, band.upper), (96, 106))
        self.assertEqual(tuple(band.evaluate(x) for x in (95, 96, 106, 107)), ('FAIL', 'PASS', 'PASS', 'FAIL'))
        single = pricing.common_band([('SELL', 100), ('BUY', 100)])
        self.assertFalse(single.empty)
        self.assertEqual(tuple(single.evaluate(x) for x in (99, 100, 101)), ('FAIL', 'PASS', 'FAIL'))
        empty = pricing.common_band([('SELL', 101), ('BUY', 100)])
        self.assertTrue(empty.empty)
        self.assertEqual(tuple(empty.evaluate(x) for x in (None, 99, 100, 101)), ('UNKNOWN', 'FAIL', 'FAIL', 'FAIL'))
        self.assertEqual(run.describe(empty), 'EMPTY')

    def test_one_price_serves_opposite_orders_without_adding_sizes(self):
        keys = ('account_sha256', 'queue_sha256', 'targets_sha256')
        version = {k: 'a' * 64 for k in keys}
        orders = {}
        for book, side, quantity in (('H', 'BUY', 3), ('B', 'SELL', 11), ('M', 'BUY', 19)):
            orders[(book, source.SIGNAL, 'SYNTHETIC')] = {
                **version, 'model': book, 'signal': source.SIGNAL, 'security_id': 'SYNTHETIC', 'trade_side': side,
                'quantity': quantity, 'mark_cents': 101, 'limit_cents': pricing.limit_cents(side, 101),
            }
        prices, quotes = run.evaluate(orders)
        self.assertEqual([r['quantity'] for r in prices], ['3', '11', '19'])
        self.assertEqual(len(quotes), 1)
        quote = quotes[0]
        self.assertEqual((quote['dependent_books'], quote['buy_books'], quote['sell_books']), ('H|B|M', 'H|M', 'B'))
        self.assertEqual(quote['joint_condition'], '96<=P<=106')
        self.assertEqual((quote['next_price_cents'], quote['price_check'], quote['actual_execution']), ('UNKNOWN',) * 3)


class SourceTests(unittest.TestCase):
    def test_all_price_fields_bound_to_tickets_and_witnesses(self):
        seen = []
        original = Path.read_bytes

        def audited(path):
            seen.append(str(path.relative_to(ROOT)))
            return original(path)

        with patch.object(Path, 'read_bytes', new=audited):
            orders, counts, hashes = source.read_inputs(ROOT)
        self.assertCountEqual(seen, source.PINS)
        self.assertEqual(hashes, source.PINS)
        tickets, _ = source.checked_table(ROOT, source.TICKETS, source.TICKET_FIELDS)
        active = {(r['model'], r['signal'], r['security_id']): r for r in tickets if int(r['change'])}
        prices, quotes = run.evaluate(orders)
        self.assertEqual((len(prices), len(quotes), counts['tickets'], counts['zero_changes'],
                          counts['cash_clipped_buys'], counts['r40_witness_terms_checked']), (41, 19, 59, 18, 27, 205))
        self.assertEqual({r['security_id'] for r in quotes}, {key[2] for key in active})
        self.assertEqual({(r['model'], r['signal'], r['security_id']) for r in prices}, set(active))
        for row in prices:
            self.assertEqual(tuple(row), run.PRICES_FIELDS)
            ticket = active[row['model'], row['signal'], row['security_id']]
            for field in source.K_FIELDS:
                self.assertEqual(row[field], ticket[field])
            change = int(ticket['change'])
            self.assertEqual(row['quantity'], str(abs(change)))
            self.assertEqual(row['trade_side'], 'BUY' if change > 0 else 'SELL')
            mark = Fraction(ticket['mark_usd'])
            expected_cents = (105 * mark).__floor__() if change > 0 else (95 * mark).__ceil__()
            self.assertEqual(Fraction(row['limit_usd']) * 100, expected_cents)
            self.assertEqual(Fraction(row['mark_usd']), mark)
            self.assertEqual((row['actual_depth'], row['actual_execution']), ('UNKNOWN', 'UNKNOWN'))
        for quote in quotes:
            selected = [r for r in prices if r['security_id'] == quote['security_id']]
            self.assertEqual(set(quote['dependent_books'].split('|')), {r['model'] for r in selected})
            self.assertTrue(any(r['trade_side'] == 'BUY' or Fraction(r['limit_usd']) * 100 > 1 for r in selected))

    def test_ticket_version_and_last_witness_mismatch_fail(self):
        tickets, _ = source.checked_table(ROOT, source.TICKETS, source.TICKET_FIELDS)
        witnesses, _ = source.checked_table(ROOT, source.WITNESSES, source.WITNESS_FIELDS)
        orders, _ = source.ticket_terms(tickets)
        altered = [*tickets[:-1], {**tickets[-1], 'targets_sha256': '0' * 64}]
        with self.assertRaisesRegex(source.Stop, 'inconsistent whole-input version'):
            source.ticket_terms(altered)
        with self.assertRaisesRegex(source.Stop, 'incomplete R40 witness coverage'):
            source.verify_witness_terms(witnesses[:-1], orders)
        altered = [*witnesses[:-1], {**witnesses[-1], 'limit_usd': '1.00'}]
        with self.assertRaisesRegex(source.Stop, 'witness pricing terms differ'):
            source.verify_witness_terms(altered, orders)

    def test_missing_input_preserves_all_stop_and_unknown_statuses(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            output = root / 'out'
            self.assertEqual(run.main(root, output), 2)
            self.assertEqual({p.name for p in output.iterdir()}, {'status.json'})
            status = json.loads((output / 'status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'], 'STOP')
            self.assertEqual(status['key'], {'path': source.TICKETS})
            self.assertEqual({k: status[k] for k in run.CONTEXT}, run.CONTEXT)

    def test_changed_pin_and_symbolic_link_are_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            path = root / source.TICKETS
            path.parent.mkdir(parents=True)
            path.write_bytes(b'changed')
            with self.assertRaisesRegex(source.Stop, 'SHA mismatch'):
                source.checked_table(root, source.TICKETS, source.TICKET_FIELDS)
            path.unlink()
            target = root / 'outside'
            target.write_bytes(b'symlink target')
            path.symlink_to(target)
            with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink opened')):
                with self.assertRaisesRegex(source.Stop, 'symlink'):
                    source.checked_table(root, source.TICKETS, source.TICKET_FIELDS)
                with self.assertRaisesRegex(source.Stop, 'not an allowed input'):
                    source.checked_table(root, 'outside', source.TICKET_FIELDS)


if __name__ == '__main__':
    unittest.main()
