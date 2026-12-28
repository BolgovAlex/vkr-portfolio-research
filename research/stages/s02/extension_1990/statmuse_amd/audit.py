"""Repeat the AMD historical candle check with independent dated closes."""

from argparse import ArgumentParser
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path

import pandas as pd

from audit_dated_candles import ordered_bars
from research.stages.s02.extension_1990.issuer_price_lookup.audit import TARGETS, compare
from research.stages.s02.extension_1990.kaggle_adjusted_probe.audit import candidates
from tools.repro import s02_kibot_daily_expansion as kibot

HERE = Path(__file__).resolve().parent
PERMNO = 61241
SPLIT = 2
URL = ('https://www.statmuse.com/money/ask/'
       'amd-stock-price-daily-from-july-1-1991-to-september-30-1992')
FIELDS = ('DATE', 'OPEN', 'HIGH', 'LOW', 'CLOSE', 'VOLUME')


class DailyTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []

    def handle_starttag(self, tag, attrs):
        node = dict(attrs)
        if tag != 'astro-island' or json.loads(node.get('opts', '{}')).get('name') != 'GridLimited':
            return
        rows = json.loads(node['props'])['data'][1]['rows'][1]
        self.tables.append([{key.lower(): row[1][key][1]['value'][1] for key in FIELDS} for row in rows])


def load_bars(raw):
    text = raw.decode()
    if 'Advanced Micro Devices' not in text:
        raise ValueError('Source page does not identify AMD')
    parser = DailyTable()
    parser.feed(text)
    if len(parser.tables) != 1 or not parser.tables[0]:
        raise ValueError('Expected one nonempty daily table')
    bars = pd.DataFrame(parser.tables[0])
    bars['date'] = pd.to_datetime(bars.date, format='%Y-%m-%d')
    if not bars.date.between('1991-07-01', '1992-09-30').all():
        raise ValueError('Observed date outside the queried period')
    bars[['open', 'high', 'low', 'close']] *= SPLIT
    bars['coherent'] = ordered_bars(bars)
    return bars.set_index('date', verify_integrity=True).sort_index()


def audit(inputs, replay, source):
    raw = source.read_bytes()
    bars = load_bars(raw)
    days, plan = candidates(inputs, replay, TARGETS)
    plan = plan.loc[plan.ticker.eq('AMD') & plan.aliases.eq('AMD')]
    if (not plan.permno.eq(PERMNO).all() or
            not pd.DatetimeIndex(plan.date.sort_values()).equals(TARGETS)):
        raise ValueError('AMD must have one dated match at each signal outside the prior admission')
    source_days = days[(days >= '1991-07-01') & (days <= '1992-09-30')]
    if len(bars.index.difference(source_days)):
        raise ValueError('Source contains a date outside the exchange calendar')
    anchor = kibot.independent_closes(inputs, plan, source_days)[PERMNO]
    prior = json.loads((HERE.parent / 'issuer_price_lookup/result.json').read_text())
    windows = {}
    for signal in TARGETS:
        end = source_days.get_loc(signal)
        sessions = source_days[end - kibot.WINDOW + 1:end + 1]
        if len(sessions) != kibot.WINDOW:
            raise ValueError('Incomplete calendar window')
        day = signal.date().isoformat()
        previous = prior['windows'][day]
        if 'AMD' in previous['added']:
            raise ValueError('AMD is already included in the published issuer count')
        result = compare(bars, anchor, sessions)
        windows[day] = {
            'first_session': sessions[0].date().isoformat(),
            'missing_source_sessions': sessions.difference(bars.index).strftime('%Y-%m-%d').tolist(),
            'prior_count': previous['after'],
            'count_if_source_basis_confirmed': previous['after'] + int(result['matched_sessions'] == kibot.WINDOW),
            **result,
        }
    return {
        'source': {'url': URL, 'sha256': sha256(raw).hexdigest(), 'bytes': len(raw), 'bars': len(bars)},
        'permno': PERMNO, 'documented_split_factor': SPLIT, 'source_adjustment_known': False,
        'full_range': {'calendar_sessions': len(source_days), **compare(bars, anchor, source_days)},
        'window_sessions': kibot.WINDOW, 'nominal_relative_tolerance': kibot.CLOSE_REL_TOL,
        'strictly_admitted_months': prior['admitted_months_after'], 'windows': windows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--replay', required=True, type=Path)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit(args.inputs, args.replay, args.source)
    rendered = json.dumps(result, indent=2, ensure_ascii=False) + '\n'
    output = HERE / 'result.json'
    if args.check:
        if output.read_text() != rendered:
            raise SystemExit('AMD historical candle result differs')
    else:
        output.write_text(rendered)
    print({date: row['matched_sessions'] for date, row in result['windows'].items()})


if __name__ == '__main__':
    main()
