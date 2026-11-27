import csv
from datetime import date
from io import StringIO
import unittest

from tools.data_foundation.sources_cta_summary import parse_summary


def cta_end_of_day(trades):
    prices = [price for _, price, _, _ in trades]
    auction = [price for _, price, _, close in trades if close]
    official_close = auction[0] if auction else prices[-1]
    volume = sum(shares for _, _, shares, _ in trades)
    output = StringIO()
    output.write('Thu May 01 21:30:00 EDT 2025 synthetic\n')
    writer = csv.writer(output, lineterminator='\n')
    writer.writerow([
        'Msg Cat/Type', 'TransTime', 'SeqNum', 'Symbol', 'instrumentType', 'partiId',
        'prevClosePriceDate', 'lastClosePrice', 'highPrice', 'lowPrice', 'openPrice',
        'totalVolume', 'shortSaleRestrictionInd', 'primaryListingMarketPartiId',
        'financialStausInd', 'numberOfParticipants',
    ])
    shared = ['SYNTHS01', 'Equity', 'BATS_BZX', '_', prices[-1], max(prices), min(prices)]
    writer.writerow(['ConsolidatedEODSummary', '_16:15:00', 1, *shared, '', volume, '', 'BATS_BZX', 0, 1])
    writer.writerow(['ParticipantEODSummary', '_16:15:00', 2, *shared, prices[0], volume, '', '', '', ''])
    return output.getvalue().encode(), official_close


class ClosingAuctionIdentificationTest(unittest.TestCase):
    def test_identical_consolidated_and_primary_summary_can_hide_different_auction_volume(self):
        ordinary = (
            ('09:30:00', 100, 100, False),
            ('10:30:00', 101, 300, False),
            ('11:30:00', 99, 300, False),
            ('15:50:00', 100, 300, False),
        )
        with_auction = ordinary + (('16:00:00', 100, 200, True),)
        without_auction = ordinary + (('15:59:59.500', 100, 200, False),)
        with_bar, with_official = cta_end_of_day(with_auction)
        without_bar, without_official = cta_end_of_day(without_auction)

        self.assertEqual(with_bar, without_bar)
        self.assertEqual(with_official, without_official)
        self.assertEqual(with_official, 100)
        self.assertEqual(sum(shares for _, _, shares, close in with_auction if close), 200)
        self.assertEqual(sum(shares for _, _, shares, close in without_auction if close), 0)
        first, *_ = parse_summary(with_bar, {'SYNTHS01'}, date(2025, 5, 1))
        second, *_ = parse_summary(without_bar, {'SYNTHS01'}, date(2025, 5, 1))
        self.assertEqual(first, second)
        mark, = first
        self.assertEqual(mark['cta_primary_listing_market'], 'BATS_BZX')
        self.assertEqual(mark['cta_primary_open_usd'], 100)
        self.assertEqual(mark['cta_primary_close_usd'], 100)
        self.assertEqual(mark['cta_primary_volume'], '1200')


if __name__ == '__main__':
    unittest.main()
