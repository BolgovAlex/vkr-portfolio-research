"""Independent stricter dated-input sensitivity of the completed H26 study."""
from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent


def sensitivity(workspace, sources):
    spec = importlib.util.spec_from_file_location('h26_original', sources/'replay.py')
    assert spec is not None and spec.loader is not None
    original = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(original)
    inputs = workspace / 'hyp_execution/inputs'
    raw = workspace / 'archive_root/.research_work/long_history'
    paths = {'development':workspace/'evidence/holding_edition.json.gz',
             'technical':workspace/'evidence/year_end.json.gz',
             'admissions': inputs/'admissions.parquet','nominal':inputs/'marks.parquet',
             'calendar':workspace/'hyp_risk/inputs/sessions.csv',
             'prices':raw/'prices/johnbrick_prices.parquet',
             'flags':raw/'universe/source/johnbrick_no_trade_days.csv'}
    keys = original.keys_in_books(paths)
    dates, identity, trust, price, source = original.series(paths, keys)
    windows = pd.read_parquet(inputs/'windows.parquet').set_index(['signal_date','security_id'], verify_integrity=True)
    data = trust.join(windows[['first_session']],how='left',validate='one_to_one')
    anchors = dates.index.to_series().shift(252)
    permitted = data.first_session <= data.index.get_level_values(0).map(anchors)
    safe = data.loc[permitted]
    calendar_available = pd.to_datetime(dates.daily_bar_available_at_utc, utc=True, format='mixed')
    for d, rows in safe.groupby(level=0):
        ix = dates.index.get_loc(d)
        assert (calendar_available.iloc[ix-252:ix+1] <= rows.signal_at_utc.min()).all()
    raw_close = pd.read_parquet(paths['prices'], columns=['date','ticker','close'], filters=[
        ('date','>=',pd.Timestamp('2015-12-01')),('date','<=',pd.Timestamp('2021-01-31')),
        ('ticker','in',sorted(keys))])
    valid_raw = raw_close.pivot(index='date', columns='ticker', values='close').reindex_like(price)
    valid_raw = np.isfinite(valid_raw) & (valid_raw > 0)
    invalid_bars = int((price.notna() & ~valid_raw).to_numpy().sum())
    market = dates, identity, safe, price.where(valid_raw), source.where(valid_raw)
    rows = []
    for tape in ('development','technical'):
        books = original.read_case(paths[tape], tape=='technical')
        for method in original.METHODS:
            case = books[method]
            rows.extend(original.evaluate_packet(tape, case, method, signal, orders, market)
                        for signal, orders in case['orders_common'])
    initial = json.loads((sources/'result.json').read_text())
    primary = original.outcome(rows)
    selected = [r for r in rows if r['status']=='scored' and r['in_primary']]
    by_key = {(r['archive'], r['method'], r['signal']): r for r in initial['rows']}
    changes = sum(by_key[r['archive'],r['method'],r['signal']]!=r for r in rows)
    changes_primary = sum(by_key[r['archive'],r['method'],r['signal']]!=r for r in selected)
    return {'source_code_sha256':original.digest(sources/'replay.py'),'source_result_sha256':original.digest(sources/'result.json'),
            'windows_sha256': original.digest(inputs/'windows.parquet'),
            'signal_rows_reduced_by_first_session':int(len(trust)-len(safe)),
            'raw_close_additionally_invalid_bars':invalid_bars,
            'changed_rows':changes,'changed_retained_primary_rows':changes_primary,
            'coverage':dict(Counter(r['status'] for r in rows)),
            'original_summary':initial['summary'],'stricter_summary':primary}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--sources', type=Path, default=HERE)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = sensitivity(args.workspace, args.sources)
    output = HERE/'review_h26_result.json'
    if args.check:
        assert result == json.loads(output.read_text())
    else:
        output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))
