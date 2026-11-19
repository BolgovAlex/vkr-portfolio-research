"""Check the ceiling of repairing three archive-wide holes using verified neighboring ratios."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/data_foundation'))
import s02_early_coverage_round3 as stage


OUT = Path(__file__).resolve().parent
SIGNALS = ('2000-01-31', '2001-04-30')
NEIGHBORS = 3


def bridge(prices, cmu, mapped, ticker, cmu_label, gap, tolerance):
    center = prices.index.get_loc(gap)
    before = prices.index[center - NEIGHBORS:center]
    after = prices.index[center + 1:center + 1 + NEIGHBORS]
    around = before.append(after)
    candidates = []
    for label in mapped.get(ticker, ()):
        vendor = prices.loc[around, label].to_numpy()
        observed = cmu.loc[around, cmu_label].to_numpy()
        on_day = prices.at[gap, label]
        if not np.isfinite(vendor).all() or not np.isfinite(observed).all() or not np.isfinite(on_day):
            continue
        factors = observed / vendor
        scale = float(np.median(factors))
        error = float(np.max(np.abs(factors / scale - 1)))
        if error <= tolerance:
            candidates.append((label, float(scale * on_day), scale, error))
    return candidates


def main():
    started = datetime.now(timezone.utc).isoformat()
    protocol = stage.read_json(OUT / 'protocol.json')
    signal_panel = pd.read_csv(OUT / 'security_dispositions.csv', parse_dates=['signal_date', 'first_warmup_bar'])
    calendar = stage.calendar_before_signals(protocol['period_start'], protocol['signal_end'])
    cmu, _, _, _ = stage.read_cmu(calendar)
    global_gaps = cmu.index[~cmu.notna().any(axis=1)]
    known = signal_panel.loc[signal_panel.signal_date.isin(pd.to_datetime(list(SIGNALS))) &
                             signal_panel.security_id.notna() & signal_panel.dated_symbol.notna()].copy()
    known['ticker'] = known.dated_symbol.map(stage.frozen.symbol_key)
    prices, mappings = stage.frozen.load_quotes(calendar, known, stage.frozen.load_json('protocol.json'))
    close = prices['close']
    cmu_map = stage.archive_symbols(cmu.columns)
    audits = []
    for row in known.itertuples(index=False):
        data = {'signal_date': row.signal_date, 'security_id': row.security_id, 'ticker': row.ticker,
                'cmu_status': row.cmu_dated_status, 'johnbrick_exact_match': row.johnbrick_status == 'matched',
                'status': 'no_unique_cmu_ticker'}
        audits.append(data)
        cmu_names = cmu_map.get(row.ticker, ())
        if len(cmu_names) != 1:
            continue
        cmu_name = cmu_names[0]
        historical = cmu.loc[row.first_warmup_bar:row.signal_date, cmu_name]
        missing = historical.index[historical.isna()]
        assert len(historical) == protocol['warmup_sessions']
        if not len(missing):
            data['status'] = 'full_window_already'
            continue
        if not missing.isin(global_gaps).all():
            data['status'] = 'additional_or_company_specific_gap'
            continue
        data['global_gap_count'] = len(missing)
        data['gap_dates'] = '|'.join(str(day.date()) for day in missing)
        solutions = [bridge(close.loc[:row.signal_date], cmu.loc[:row.signal_date], mappings,
                            row.ticker, cmu_name, gap, protocol['relative_tolerance']) for gap in missing]
        if any(len(current) != 1 for current in solutions):
            data['status'] = 'global_only_but_no_unique_neighbor_bridge'
            continue
        selected = [current[0] for current in solutions]
        if len({bridge[0] for bridge in selected}) != 1:
            data['status'] = 'different_bridged_series'
            continue
        data.update(status='unique_neighbor_bridge', vendor_label=selected[0][0],
                    candidate_restored_close='|'.join(str(round(item[1], 8)) for item in selected),
                    maximum_scale_error=max(item[3] for item in selected))
    evidence = pd.DataFrame(audits)
    summary = evidence.groupby(['signal_date', 'status']).size().rename('rows').reset_index()
    files = ('cmu_gap_bridge_rows.csv', 'cmu_gap_bridge_summary.csv')
    for name, frame in zip(files, [evidence, summary]):
        frame.to_csv(OUT / name, index=False, lineterminator='\n')
    report = {'started_at': started, 'completed_at': datetime.now(timezone.utc).isoformat(),
              'signals': SIGNALS, 'neighbours_each_side': NEIGHBORS,
              'global_archive_days_with_no_usable_data': [str(day.date()) for day in global_gaps],
              'inputs': {path.name: stage.digest(path) for path in (Path(__file__), OUT / 'run.json',
                                                                  OUT / 'security_dispositions.csv')},
              'outputs': {name: stage.digest(OUT / name) for name in files}}
    (OUT / 'cmu_gap_bridge_run.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(summary.to_string(index=False))
    print(evidence.groupby(['signal_date', 'status', 'johnbrick_exact_match']).size().to_string())


if __name__ == '__main__':
    main()
