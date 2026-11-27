import csv
import gzip
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from research.completion.s01_cta_prior_day import audit


class PriorDayAuditTest(unittest.TestCase):
    def test_marks_original_and_corrected_conditions_at_the_right_trade_date(self):
        fields = [
            'Msg Cat/Type', 'ParticipandID', 'TransTime', 'SeqNum', 'Symbol', 'saleCondition',
            'tradePrice', 'tradeVolume', 'priorDay/Time', 'origSaleCondition', 'origTradePrice',
            'origTradeVolume', 'origPriorDay',
        ]
        day = '_10/02/2023 16:00:00'
        another_day = '_09/29/2023 16:00:00'
        rows = [
            ('PriorDayTrade', 'NYSE', '_10:00:00', 1, 'A', ' 6  ', '100', '10', day, '', '', '', ''),
            ('PriorDayTradeCorr', 'NYSE', '_10:00:01', 2, 'B', ' 9  ', '100', '15', another_day,
             '   M', '100', '0', day),
            ('PriorDayTradeCorr', 'NYSE', '_10:00:02', 3, 'C', ' 6  ', '100', '8', another_day,
             '   I', '100', '8', day),
            ('PriorDayTrade', 'NYSE', '_10:00:03', 4, 'D', ' 6  ', '100', '6', another_day, '', '', '', ''),
        ]
        body = StringIO()
        writer = csv.writer(body, lineterminator='\n')
        writer.writerow(fields)
        writer.writerows(rows)
        snapshot = f'Tue Oct 03 21:30:00 EDT 2023 prod\n{body.getvalue()}total 4\n'.encode()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'CTA.Summary.PRIORDAY.20231003.csv.gz').write_bytes(gzip.compress(snapshot, mtime=0))
            with patch.object(audit, 'report_dates', return_value={'2023-10-02': '2023-10-03'}):
                reports, details, evidence = audit.audit(root)
        self.assertEqual(evidence['rows_referencing_boundary'], 3)
        self.assertEqual(evidence['matched_rows_any_condition'], 2)
        self.assertEqual(evidence['condition_6_rows'], 1)
        self.assertEqual(evidence['condition_M_rows'], 1)
        self.assertEqual(evidence['condition_9_rows'], 0)
        self.assertEqual([r['ticker'] for r in csv.DictReader(StringIO(details))], ['A', 'B'])
        self.assertEqual(reports[0]['report_rows'], 4)


if __name__ == '__main__':
    unittest.main()
