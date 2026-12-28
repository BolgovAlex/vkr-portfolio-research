"""Repeat the AAPL daily candle extension without joining price histories."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from research.stages.s02.extension_1990.audit_dated_candles import ordered_bars
from research.stages.s02.extension_1990.issuer_price_lookup.audit import compare
from tools.repro import s02_kibot_daily_expansion as kibot
from tools.repro import s02_yahoo_historical_symbols as yahoo


HERE = Path(__file__).resolve().parent
PERMNO = 14593
YAHOO = yahoo.OUT / 'result.json'
ISSUER = HERE.parent / 'issuer_price_lookup/result.json'
SOURCE = ('https://eodhd.com/api/eod/AAPL.US?from=1989-01-01&to=1996-02-29'
          '&period=d&api_token=demo&fmt=json')
SOURCE_SHA256 = '05b42e165a74eaa68fbe3fd072599c684964533386541537807c476b7b577611'
FIELDS = ['date', 'open', 'high', 'low', 'close', 'adjusted_close', 'volume']


def audit(inputs, replay, raw):
    content = raw.read_bytes()
    if sha256(content).hexdigest() != SOURCE_SHA256:
        raise ValueError('The AAPL source bytes differ from the frozen EODHD response')
    bars = pd.DataFrame(json.loads(content))
    if list(bars.columns) != FIELDS:
        raise ValueError('The AAPL response does not have the published EODHD fields')
    bars['date'] = pd.to_datetime(bars.date, format='%Y-%m-%d')
    if (not bars.date.is_unique or not bars.date.is_monotonic_increasing
            or not bars.date.between('1989-01-01', '1996-02-29').all()):
        raise ValueError('The dates must be unique, ordered and inside the archived request')
    bars['coherent'] = ordered_bars(bars)
    bars = bars.set_index('date')

    _, days, plan = yahoo.candidate_plan(inputs, replay)
    recorded = pd.read_csv(yahoo.OUT / 'added_issues.csv', parse_dates=['date'])
    selected = plan.loc[plan.ticker.eq('AAPL') & plan.provider_symbol.eq('AAPL')].copy()
    selected = selected.loc[~selected.date.isin(recorded.loc[recorded.permno.eq(PERMNO), 'date'])]
    if not selected.permno.eq(PERMNO).all() or selected.date.duplicated().any():
        raise ValueError('Unexpected historical issue linkage for AAPL')
    anchor = kibot.independent_closes(inputs, selected, days)[PERMNO]

    yahoo_report = json.loads(YAHOO.read_text())
    issuer_report = json.loads(ISSUER.read_text())
    windows = {}
    for day in selected.date.sort_values():
        pos = days.get_loc(day)
        sessions = days[pos - kibot.WINDOW + 1:pos + 1]
        if len(sessions) != kibot.WINDOW:
            raise ValueError('The nominal check requires all 253 scheduled sessions')
        date_str = day.date().isoformat()
        reference = compare(bars, anchor, sessions)
        before = yahoo_report['windows'][date_str]['after']
        issuer_window = issuer_report['windows'].get(date_str)
        if issuer_window:
            if issuer_window['before'] != before or 'AAPL' in issuer_window['added']:
                raise ValueError('The issuer overlay is inconsistent with the AAPL candidate')
            before = issuer_window['after']
        accepted = reference['matched_sessions'] == kibot.WINDOW
        windows[date_str] = {'first_session': sessions[0].date().isoformat(), 'before': before,
                             'after': before + int(accepted), 'added_aapl': accepted, **reference}
    base = issuer_report['admitted_months_after']
    return {
        'source': {'url': SOURCE, 'sha256': SOURCE_SHA256, 'bytes': len(content), 'rows': len(bars),
                   'first_date': bars.index[0].date().isoformat(), 'last_date': bars.index[-1].date().isoformat(),
                   'price_fields': 'open/high/low/close as traded, volume positive, adjusted_close unused'},
        'symbol': 'AAPL', 'permno': PERMNO, 'months': yahoo_report['months'],
        'minimum_names': kibot.MIN_NAMES, 'window_sessions': kibot.WINDOW,
        'nominal_relative_tolerance': kibot.CLOSE_REL_TOL,
        'yahoo_result_sha256': sha256(YAHOO.read_bytes()).hexdigest(),
        'previous_result_sha256': sha256(ISSUER.read_bytes()).hexdigest(),
        'tested_months': len(windows), 'added_issue_months': sum(r['added_aapl'] for r in windows.values()),
        'admitted_months_before': base,
        'admitted_months_after': base + sum(r['before'] < kibot.MIN_NAMES <= r['after'] for r in windows.values()),
        'windows': windows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    for arg in ('inputs', 'replay', 'raw'):
        parser.add_argument(f'--{arg}', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    evidence = audit(args.inputs, args.replay, args.raw)
    rendered = json.dumps(evidence, indent=2) + '\n'
    target = HERE / 'result.json'
    if args.check:
        if target.read_text() != rendered:
            raise SystemExit('The EODHD AAPL extension differs from the reviewed result')
    else:
        target.write_text(rendered)
    print({k: evidence[k] for k in ('tested_months', 'added_issue_months', 'admitted_months_before',
                                     'admitted_months_after')})


if __name__ == '__main__':
    main()
