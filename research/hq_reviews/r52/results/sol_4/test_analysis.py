"""Авторские проверки передачи замороженных очередей в расчет"""

import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r52.results.sol_4.inputs import FORMS, KEYS, KIT, POSITIONS, Sources
from research.hq_reviews.r52.results.sol_4.run import minimum_rows, run_all


class AnalysisTests(unittest.TestCase):
    def test_only_frozen_queue_inputs_precede_outcome_reads(self):
        pinned = Sources.pinned
        opened = []

        def trace(sources, path):
            opened.append(path)
            return pinned(sources, path)

        with tempfile.TemporaryDirectory() as work, patch.object(Sources, 'pinned', trace):
            out = Path(work)
            run_all(Sources(ROOT), out)
            with (out / 'minimum_sets.csv').open() as handle:
                minima = list(csv.DictReader(handle))
            with (out / 'priorities.csv').open() as handle:
                priorities = list(csv.DictReader(handle))
        self.assertEqual(opened, [KIT, POSITIONS, KEYS, FORMS])
        self.assertEqual(len(minima), 22)
        self.assertEqual(len(priorities), 66)
        sell = [row for row in minima if row['claim']=='A_H']
        self.assertTrue(all(row['initial_sign']=='-1' and row['status']=='PROVED' for row in sell))

    def test_incompatible_band_has_no_certificate(self):
        price = {'P:A': {'value': 11, 'low': 0, 'high': 10, 'symbol': 'A'}}
        claims = {'A_H': {'constant_micro': 1, 'coefficients': {'P:A':1}, 'known_micro':12, 'sign':1,
                          'family':'ACTIVE', 'model':'H', 'pair':''}}
        open_, band = minimum_rows(price, claims, {'OPEN':'OK','BAND20':'INCOMPATIBLE'})
        self.assertEqual((open_['status'], open_['minimum_prices'], open_['margin_micro']), ('PROVED', 0, 1))
        self.assertEqual((band['status'], band['minimum_prices'], band['margin_micro']), ('INCOMPATIBLE', '', ''))


if __name__ == '__main__':
    unittest.main()
