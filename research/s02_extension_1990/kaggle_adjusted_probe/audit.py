"""Screen a historical adjusted price archive against the frozen S02 nominal gate."""

from argparse import ArgumentParser
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from audit_dated_candles import ordered_bars
from tools.repro import s02_kibot_daily_expansion as kibot
from tools.repro import s02_yahoo_historical_symbols as yahoo

HERE = Path(__file__).resolve().parent
TARGET = pd.DatetimeIndex(['1992-06-30', '1992-09-30'])
AMD = 61241
AMD_SPLIT_FACTOR = 2


def candidates(inputs, replay, signals=TARGET):
    _, days, plan = kibot.source_plan(inputs, replay)
    accepted = pd.concat([
        pd.read_csv(kibot.OUT / 'added_issues.csv', parse_dates=['date']),
        pd.read_csv(yahoo.OUT / 'added_issues.csv', parse_dates=['date']),
    ])
    keys = ['date', 'permno']
    plan = plan.loc[plan.date.isin(signals)]
    plan = plan.loc[~pd.MultiIndex.from_frame(plan[keys]).isin(pd.MultiIndex.from_frame(accepted[keys]))]
    plan = plan.explode('aliases').dropna(subset=['aliases'])
    return days, plan


def read_members(symbols, read_member):
    quotes = {}
    members = {}
    for symbol in symbols:
        path = f'Data/Stocks/{symbol.lower()}.us.txt'
        try:
            data = read_member(path)
        except (FileNotFoundError, KeyError):
            continue
        members[path] = {'bytes': len(data), 'sha256': sha256(data).hexdigest()}
        frame = pd.read_csv(BytesIO(data), parse_dates=['Date'])
        frame.columns = frame.columns.str.lower()
        frame = frame.drop_duplicates('date', keep=False)
        frame['valid'] = ordered_bars(frame)
        quotes[symbol] = frame.set_index('date')
    return quotes, members


def window_rows(plan, quotes, anchor, days, signal):
    end = days.get_loc(signal)
    window = days[end - kibot.WINDOW + 1:end + 1]
    assert len(window) == kibot.WINDOW
    counts = dict(candidate_alias_pairs=len(plan), pairs_with_any_valid_bar=0,
                  pairs_with_all_valid_bars=0, nominal_matches=0)
    amd_report = None
    for row in plan.itertuples(index=False):
        if row.aliases not in quotes:
            continue
        provider = quotes[row.aliases].reindex(window)
        prc = anchor.loc[window, row.permno]
        valid = prc.gt(0) & np.isfinite(prc) & provider.valid.eq(True)
        if not valid.any():
            continue
        counts['pairs_with_any_valid_bar'] += 1
        counts['pairs_with_all_valid_bars'] += int(valid.all())
        close = provider.close[valid]
        reference = prc[valid]
        nominal = close.sub(reference).abs().le(kibot.CLOSE_REL_TOL * reference)
        counts['nominal_matches'] += int(valid.all() and nominal.all())
        if row.permno == AMD and row.aliases == 'AMD':
            assert amd_report is None
            restored = close * AMD_SPLIT_FACTOR
            error = restored.sub(reference).abs().div(reference)
            failures = [
                {'session': day.date().isoformat(), 'archive_close': float(close[day]),
                 'restored_close': round(float(restored[day]), 8), 'crsp_close': float(reference[day]),
                 'relative_error': round(float(error[day]), 12)}
                for day in error.index[error.gt(kibot.CLOSE_REL_TOL)]
            ]
            amd_report = {'valid_bars': int(valid.sum()), 'sessions_matching': int(
                error.le(kibot.CLOSE_REL_TOL).sum()), 'mismatches': failures}
    assert amd_report is not None
    return {**counts, 'first_session': window[0].date().isoformat(), 'amd': amd_report}


def run(inputs, replay, read_member):
    days, plan = candidates(inputs, replay)
    symbols = sorted(plan.aliases.unique())
    quotes, members = read_members(symbols, read_member)
    anchor = kibot.independent_closes(inputs, plan, days)
    previous = json.loads((yahoo.OUT / 'result.json').read_text())
    windows = {}
    for signal in TARGET:
        key = signal.date().isoformat()
        windows[key] = window_rows(plan.loc[plan.date.eq(signal)], quotes, anchor, days, signal)
        windows[key]['released_names'] = previous['windows'][key]['after']
    return {
        'source': 'https://www.kaggle.com/datasets/borismarjanovic/price-volume-data-for-all-us-stocks-etfs',
        'archive_etag': '6fb781fc688dbb9165ddb4897a5d08bb',
        'archive_bytes': 515591518,
        'requested_symbols': len(symbols),
        'archived_members': len(members),
        'members': members,
        'window_sessions': kibot.WINDOW,
        'nominal_relative_tolerance': kibot.CLOSE_REL_TOL,
        'amd_split_factor': AMD_SPLIT_FACTOR,
        'admitted_months_released': previous['admitted_months_after'],
        'windows': windows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--replay', required=True, type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--archive', type=Path)
    source.add_argument('--members', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.archive:
        with ZipFile(args.archive) as archive:
            report = run(args.inputs, args.replay, archive.read)
    else:
        report = run(args.inputs, args.replay, lambda item: (args.members / Path(item).name).read_bytes())
    rendered = json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + '\n'
    if args.check:
        if rendered != (HERE / 'result.json').read_text():
            raise SystemExit('S02 result or source members differ')
    else:
        (HERE / 'result.json').write_text(rendered)
    print(json.dumps(report['windows'], ensure_ascii=False))


if __name__ == '__main__':
    main()
