"""Check issuer-hosted daily bars against the early S02 nominal price gate."""

from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from audit_dated_candles import ordered_bars
from research.stages.s02.extension_1990.kaggle_adjusted_probe.audit import candidates
from tools.repro import s02_kibot_daily_expansion as kibot
from tools.repro import s02_yahoo_historical_symbols as yahoo

HERE = Path(__file__).resolve().parent
TARGETS = pd.DatetimeIndex(['1992-06-30', '1992-07-31', '1992-08-31', '1992-09-30'])


def load_view(path, symbol, source, provider, adjustment, price_factor):
    raw = path.read_bytes()
    view = json.loads(raw)
    if (view['symbol'], view['source'], view['provider'], view['adjustment_mode']) != (
        symbol, source, provider, adjustment,
    ):
        raise ValueError(f'Unexpected view for {symbol}')
    bars = pd.DataFrame(view['data'])
    bars['date'] = pd.to_datetime(bars.date)
    if not bars.date.is_unique or not bars.date.between(view['from'], view['to']).all():
        raise ValueError(f'Duplicate date or date outside the selected range for {symbol}')
    volume = bars.volume_display.str.extract(r'^([0-9.]+)([km]?)$')
    bars['volume'] = pd.to_numeric(volume[0], errors='coerce') * volume[1].map({'': 1, 'k': 1000, 'm': 1000000})
    for field in ('open', 'high', 'low', 'close'):
        values = pd.to_numeric(bars[field], errors='coerce')
        bars[field] = values * price_factor.numerator / price_factor.denominator
    bars['coherent'] = ordered_bars(bars)
    receipt = {'source': source, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest(),
               'rows': len(bars), 'coherent_bars': int(bars.coherent.sum()), 'price_factor': float(price_factor)}
    return bars.set_index('date'), receipt


def compare(bars, anchor, sessions):
    observations = bars.reindex(sessions)
    nominal = anchor.loc[sessions]
    valid = observations.coherent.eq(True) & nominal.gt(0) & np.isfinite(nominal)
    residual = (observations.close - nominal).abs()
    matches = valid & residual.le(kibot.CLOSE_REL_TOL * nominal)
    error = residual[valid].div(nominal[valid])
    mismatches = [
        {'session': session.date().isoformat(), 'restored_close': float(observations.at[session, 'close']),
         'crsp_close': float(nominal.at[session]), 'relative_error': round(float(error[session]), 12)}
        for session in error.index[~matches.loc[error.index]]
    ]
    return {'valid_bars': int(valid.sum()), 'matched_sessions': int(matches.sum()),
            'max_relative_close_error': round(float(error.max()), 12) if len(error) else None,
            'price_mismatches': mismatches}


def audit(inputs, replay, raw):
    sources = {
        'AMD': (61241, 'amd-issuer-qmod.json', 'https://ir.amd.com/stock-data/price-history',
                'QuoteMedia', 'Unadjusted', Fraction(1)),
        'PNC': (60442, 'pnc-issuer-qmod.json', 'https://investor.pnc.com/shareholder-info/historical-data',
                'QuoteMedia', 'Unadjusted', Fraction(2)),
        'UIS': (10890, 'uis-issuer-ir.json', 'https://ir.unisys.com/stock-information/historic-stock-lookup',
                'Unisys Historic Stock Price Lookup', 'Split-adjusted', Fraction(1, 10)),
    }
    days, plan = candidates(inputs, replay, TARGETS)
    plan = plan.loc[plan.aliases.isin(sources) & plan.ticker.eq(plan.aliases)]
    anchor = kibot.independent_closes(inputs, plan, days)
    prior = json.loads((yahoo.OUT / 'result.json').read_text())
    receipts, series = {}, {}
    for symbol, (_, filename, url, provider, adjustment, factor) in sources.items():
        series[symbol], receipts[symbol] = load_view(raw / filename, symbol, url, provider, adjustment, factor)
    windows = {}
    for signal in TARGETS:
        end = days.get_loc(signal)
        sessions = days[end - kibot.WINDOW + 1:end + 1]
        assert len(sessions) == kibot.WINDOW
        results = {}
        for row in plan.loc[plan.date.eq(signal)].itertuples(index=False):
            symbol = row.aliases
            permno = sources[symbol][0]
            if row.permno != permno or symbol in results:
                raise ValueError(f'Unexpected dated security linkage for {symbol}')
            results[symbol] = {'permno': permno, **compare(series[symbol], anchor[permno], sessions)}
        day = signal.date().isoformat()
        before = prior['windows'][day]['after']
        added = [symbol for symbol, result in results.items() if result['matched_sessions'] == kibot.WINDOW]
        windows[day] = {'first_session': sessions[0].date().isoformat(), 'before': before,
                        'after': before + len(added), 'added': added, 'tested': results}
    return {'sources': receipts, 'window_sessions': kibot.WINDOW,
            'minimum_names': kibot.MIN_NAMES, 'nominal_relative_tolerance': kibot.CLOSE_REL_TOL,
            'admitted_months_before': prior['admitted_months_after'],
            'admitted_months_after': prior['admitted_months_after'] + sum(
                window['before'] < kibot.MIN_NAMES <= window['after'] for window in windows.values()),
            'windows': windows}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--replay', required=True, type=Path)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit(args.inputs, args.replay, args.raw)
    rendered = json.dumps(result, indent=2, ensure_ascii=False) + '\n'
    if args.check:
        if (HERE / 'result.json').read_text() != rendered:
            raise SystemExit('Issuer price lookup result differs')
    else:
        (HERE / 'result.json').write_text(rendered)
    print({day: (row['before'], row['after'], row['added']) for day, row in result['windows'].items()})


if __name__ == '__main__':
    main()
