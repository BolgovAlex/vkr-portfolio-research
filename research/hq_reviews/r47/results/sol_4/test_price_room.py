"""Авторские проверки расходов при общей цене выпуска"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r47.results.sol_4.inputs import FIRST_SIGNAL, MODELS, Stop
from research.hq_reviews.r47.results.sol_4.price_room import FIRST_EXECUTION, analyze_prices


FEE_MULTIPLIER = Fraction(10_003, 10_000)


def packet(examples):
    orders, fills = [], []
    for model, security, quantity, archive_price, limit_price in examples:
        key = dict(model=model, security_id=security, signal=FIRST_SIGNAL, execution=FIRST_EXECUTION)
        orders.append(dict(**key, signed_order=str(quantity), order_limit_usd=limit_price))
        fills.append(dict(**key, archived_fill=str(quantity), fill_price_usd=archive_price))
    return orders, fills


def rows(tables, file):
    fields, records = tables[file]
    for row in records:
        if set(row) != set(fields):
            raise AssertionError('Поля строки не совпадают со схемой CSV')
    return records


class PriceRoomTests(unittest.TestCase):
    def test_exact_costs_with_fee_on_rational_price(self):
        examples = [(model, 'A', 105, '4673/50', '94.99') for model in MODELS]
        results = analyze_prices(*packet(examples))
        expected_archive = 105 * Fraction(4673, 50) * FEE_MULTIPLIER
        expected_limit = 105 * Fraction('94.99') * FEE_MULTIPLIER
        for row in rows(results, 'price_room.csv'):
            self.assertEqual(row['quantity'], 105)
            self.assertEqual(Fraction(row['archive_debit_usd']), expected_archive)
            self.assertEqual(Fraction(row['limit_debit_usd']), expected_limit)
            self.assertEqual(Fraction(row['room_usd']), expected_limit - expected_archive)
        for row in rows(results, 'price_curve.csv'):
            midpoint = Fraction(row['archive_debit_usd']) + Fraction(row['slope_usd']) / 2
            self.assertEqual(midpoint, (expected_archive + expected_limit) / 2)

    def test_caps_and_pair_differences_under_shared_shock(self):
        results = analyze_prices(*packet([
            ('H', 'A', 4, '5', '7'),
            ('B', 'A', 2, '5', '7'), ('B', 'Y', 1, '12', '12'),
            ('M', 'A', 1, '5', '7'), ('M', 'Y', 1, '12', '12'),
        ]))
        baseline, applied, unchanged = rows(results, 'price_scenario.csv')
        self.assertEqual(Fraction(baseline['h_minus_b_usd']), -2 * FEE_MULTIPLIER)
        self.assertEqual(applied['security_id'], 'A')
        self.assertEqual((Fraction(applied['archive_price_usd']), Fraction(applied['limit_price_usd'])), (5, 7))
        self.assertEqual(Fraction(applied['h_debit_usd']), 28 * FEE_MULTIPLIER)
        self.assertEqual(Fraction(applied['b_debit_usd']), 26 * FEE_MULTIPLIER)
        self.assertEqual(Fraction(applied['m_debit_usd']), 19 * FEE_MULTIPLIER)
        self.assertEqual(Fraction(applied['h_minus_b_usd']), 2 * FEE_MULTIPLIER)
        self.assertEqual(Fraction(applied['h_minus_m_usd']), 9 * FEE_MULTIPLIER)
        self.assertEqual(Fraction(applied['b_minus_m_usd']), 7 * FEE_MULTIPLIER)
        self.assertEqual(unchanged['issue_room_usd'], '0')
        actual = {model: Fraction(unchanged[model.lower() + '_debit_usd']) for model in MODELS}
        expected = {row['model']: Fraction(row['limit_debit_usd']) for row in rows(results, 'price_curve.csv')}
        self.assertEqual(actual, expected)

    def test_concentration_ties_exact_threshold_and_input_order(self):
        examples = [(m, sid, 9 if (m, sid) == ('H', 'A') else 1, '1', '2')
                    for m in MODELS for sid in ('Z', 'A')]
        orders, fills = packet(examples)
        results = analyze_prices(orders, fills)
        self.assertEqual(results, analyze_prices(reversed(orders), reversed(fills)))
        ranking_b = [row['security_id'] for row in rows(results, 'price_ranking.csv') if row['model'] == 'B']
        self.assertEqual(ranking_b, ['A', 'Z'])
        counts = {row['model']: (row['min_issues_50'], row['min_issues_90'])
                  for row in rows(results, 'price_concentration.csv')}
        self.assertEqual(counts, {'H': (1, 1), 'B': (1, 2), 'M': (1, 2), 'JOINT': (1, 2)})

    def test_zero_room_has_zero_required_issues_and_undefined_share(self):
        results = analyze_prices(*packet([(model, 'A', 1, '2', '2') for model in MODELS]))
        for row in rows(results, 'price_concentration.csv'):
            self.assertEqual((row['positive_room_issues'], row['min_issues_50'], row['min_issues_90']), (0, 0, 0))
        for row in rows(results, 'price_ranking.csv') + rows(results, 'price_scenario.csv'):
            self.assertEqual(row['cumulative_fraction'], 'UNDEFINED')

    def test_first_packet_only_and_missing_or_bad_evidence_stops(self):
        orders, fills = packet([(model, 'A', 1, '1', '2') for model in MODELS])
        expected = analyze_prices(orders, fills)
        self.assertEqual(analyze_prices(orders + [{'signal': '2020-01-31'}], fills), expected)
        for damaged in (fills[:-1], fills + fills[:1], [{**fills[0], 'archived_fill': '0'}, *fills[1:]],
                        [{**fills[0], 'fill_price_usd': '3'}, *fills[1:]],
                        [{**fills[0], 'fill_price_usd': '1/0'}, *fills[1:]]):
            with self.subTest(damaged=damaged), self.assertRaises(Stop):
                analyze_prices(orders, damaged)

    def test_conflicting_common_price_or_limit_stops(self):
        orders, fills = packet([(model, 'A', 1, '1', '2') for model in MODELS])
        with self.assertRaises(Stop):
            analyze_prices([{**orders[0], 'order_limit_usd': '3'}, *orders[1:]], fills)
        with self.assertRaises(Stop):
            analyze_prices(orders, [{**fills[0], 'fill_price_usd': '3/2'}, *fills[1:]])


if __name__ == '__main__':
    unittest.main()
