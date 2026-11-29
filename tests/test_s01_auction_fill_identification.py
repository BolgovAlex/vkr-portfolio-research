from decimal import Decimal
from itertools import product
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
ITCH_WITNESS = ROOT / 'research/algorithm_growth/auction_itch_development/verification.json'


def clear_at_limit(sell, buy_queue):
    remaining = sell
    allocation = []
    for size in buy_queue:
        filled = min(remaining, size)
        allocation.append(filled)
        remaining -= filled
    return allocation


class ClosingAuctionIdentificationTests(unittest.TestCase):
    def test_every_integer_fill_between_the_bounds_is_attainable(self):
        for buy, sell, order in product(range(9), range(1, 9), range(1, 9)):
            observed = {clear_at_limit(sell, [ahead, order, buy - ahead])[1] for ahead in range(buy + 1)}
            lower = min(order, max(0, sell - buy))
            upper = min(order, sell)
            self.assertEqual(observed, set(range(lower, upper + 1)))

    def test_print_volume_does_not_fix_a_counterfactual_fill(self):
        source = json.loads(ITCH_WITNESS.read_bytes())
        row, = (r for r in source['matched_development_marks'] if r['ticker'] == 'AAPL')
        self.assertEqual(source['primary_itch']['date'], '2019-12-30')
        self.assertEqual(Decimal(row['auction_close_usd']), Decimal('291.52'))
        market_volume = row['shares']
        self.assertEqual(market_volume, 1_335_177)

        for ahead, expected in [(market_volume, 0), (0, 100)]:
            behind = market_volume - ahead
            self.assertEqual(sum(clear_at_limit(market_volume, [ahead, behind])), market_volume)
            allocated = clear_at_limit(market_volume, [ahead, 100, behind])
            self.assertEqual(sum(allocated), market_volume)
            self.assertEqual(allocated[1], expected)

    def test_counterfactual_fill_can_exceed_the_historical_print(self):
        historical_buy, sell, new_order = 50, 150, 100
        self.assertEqual(sum(clear_at_limit(sell, [historical_buy])), 50)
        self.assertEqual(clear_at_limit(sell, [historical_buy, new_order]), [50, 100])


if __name__ == '__main__':
    unittest.main()
