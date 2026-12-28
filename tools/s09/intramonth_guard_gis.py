"""Repeat the frozen 2015 S09 policies with one issuer-confirmed GIS dividend."""

from argparse import ArgumentParser
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from tools.s09 import intramonth_guard as original
from tools.stage_close.s03 import ROOT, load_json


OUT = ROOT / 'research/stages/s09/intramonth_guard_gis'
PROTOCOL = OUT / 'protocol.json'


def check_unchanged_prefix():
    base = pd.read_csv(original.OUT / 'daily.csv', dtype=str).query('window == "2015_2016"')
    current = pd.read_csv(OUT / 'daily.csv', dtype=str)
    columns = base.columns.drop('common_prefix')
    cutoff = base.query('common_prefix == "True"').date.max()
    pd.testing.assert_frame_equal(base[base.date <= cutoff][columns].reset_index(drop=True),
                                  current[current.date <= cutoff][columns].reset_index(drop=True))
    base = pd.read_csv(original.OUT / 'orders.csv', dtype=str).query('window == "2015_2016"')
    current = pd.read_csv(OUT / 'orders.csv', dtype=str)
    pd.testing.assert_frame_equal(base[base.attempt_date <= cutoff].reset_index(drop=True),
                                  current[current.attempt_date <= cutoff].reset_index(drop=True))
    print('Original NAV and order prefix unchanged through', cutoff, flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    options = parser.parse_args()
    amendment = load_json(PROTOCOL)
    base_path, event_path = (ROOT / amendment[key] for key in ('base_protocol', 'event_file'))
    settings = {**load_json(base_path), **amendment}
    inputs, witnesses = original.nominal_inputs()
    assert original.terms.r3.apply_cash(inputs[1], event_path) == {'added': amendment['expected_supported_records']}
    source = (inputs, [*witnesses, base_path, event_path, Path(__file__)])
    with patch.object(original, 'nominal_inputs', return_value=source), patch.object(original, 'OUT', OUT), \
            patch.object(original, 'PROTOCOL', PROTOCOL):
        original.run(settings, options.check, datetime.now(timezone.utc).isoformat())
    check_unchanged_prefix()


if __name__ == '__main__':
    main()
