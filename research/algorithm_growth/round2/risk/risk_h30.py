"""Value the exact frozen M03 opening lots on archived development market paths."""

import argparse
from decimal import Decimal as D, ROUND_HALF_UP, localcontext
import gzip
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd


HERE = Path(__file__).resolve().parent
FILES = {
    'archive': '.research_work/long_history/prices/johnbrick_prices.parquet',
    'halts': '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv',
    'events': 'data/release_v1/prices/events.csv.gz',
    'marks': 'research/stage_close/s04_causal/nominal_signal_marks.parquet',
    'year_end': 'research/completion/m03_wide_development/year_end.json.gz',
    'holding_edition': 'research/completion/m03_long_common/holding_edition.json.gz',
    'previous': 'research/algorithm_growth/preflight/policies/h30.json',
    'apple_archive': 'data/validated_pilot/prices_candidate.csv',
    'apple_reference': 'data/iterations/i2_resolution_20261117/nominal_2020_cases.csv',
}
METHODS = ('kelly', 'markowitz')
ORIGINS = {'holding_edition': '2017-03-31', 'year_end': '2019-12-31'}
CENTS = D('.01')
APPLE_ID = 'CUSIP.037833100'
SOURCES = {'yahoo', 'tiingo', 'crsp', 'kaggle', 'wiki'}


def resolve(root, local, name):
    exact = root / FILES[name]
    return exact if exact.is_file() else local / exact.name


def quote(value):
    return D(str(value)).quantize(CENTS, ROUND_HALF_UP)


def load_books(paths):
    def load(name):
        return json.loads(gzip.decompress(paths[name].read_bytes()))
    return {'year_end': load('year_end')['pvh_cases']['2020-03-19']['methods'],
            'holding_edition': load('holding_edition')['methods']}


def prefix_and_maxdraw(nav):
    peak, maximum = D(0), D(0)
    for point in nav:
        peak = max(peak, point)
        maximum = max(maximum, 1 - point / peak)
    return maximum


def inspect_apple(paths, prices, calendar):
    candidates = pd.read_csv(paths['apple_archive'])
    nominal = pd.read_csv(paths['apple_reference'], dtype={'close': str})
    references = {}
    for row in nominal.loc[nominal.ticker.eq('AAPL') & nominal.date.between('2020-11-03', calendar[-1])].itertuples():
        assert row.reverse_factor == 1
        references[row.date] = quote(row.close)
    nasdaq = {row.date: quote(row.close) for row in
              candidates.loc[candidates.ticker.eq('AAPL') & candidates.date.between('2020-11-03', calendar[-1])].itertuples()}
    actual = {str(i.date()): quote(prices.at[(i, 'AAPL'), 'close'])
              for i in pd.to_datetime([d for d in calendar if d >= '2020-11-03'])}
    missing = sorted(set(actual) - set(nasdaq) | (set(actual) - set(references)))
    differences = {day: str(max(abs(nasdaq[day] - value), abs(references[day] - value)))
                   for day, value in actual.items() if day in nasdaq and day in references
                   and max(abs(nasdaq[day] - value), abs(references[day] - value)) > CENTS}
    return {'archive_first_close_usd': str(actual['2020-11-03']), 'coincident_source_dates': len(actual) - len(missing),
            'missing_cross_provider_dates': missing, 'price_disagreements_over_cent': differences,
            'overlay_role': 'valuation only of existing frozen Apple shares, no new authorization to trade'}


def freeze(case, calendar, raw, released_events, signal_marks, check_marks, origins, halts):
    cash = D(case['daily_common'][0]['nav_usd'])
    signal = case['decisions'][origins]
    fill_day = signal['after_trade']['execution_session']
    original = [entry for entry in case['fills_common'] if entry[0] == fill_day]
    initial_fills = {key: (D(quantity), D(price), D(fee)) for _, key, quantity, price, fee in original}
    assert len(initial_fills) == len(original) and all(q > 0 for q, _, _ in initial_fills.values())
    assert set(initial_fills) <= set(signal_marks.index)
    anchor = {key: signal_marks.loc[key] for key in initial_fills}
    # Use the released as-of nominal scale from the opening signal. Later split ratios come from the separate events registry.
    scale = {key: D(str(anchor[key].provider_to_nominal_scale)).quantize(D('.00001'), ROUND_HALF_UP)
             for key in initial_fills}
    actual_fills = {(row[0], row[1]): D(row[3]) for row in case['fills_common'] if row[1] in anchor}
    released = {}
    for key, row in anchor.items():
        entries = released_events.loc[released_events.security_id.eq(row.v1_security_id)]
        assert not entries.duplicated(['event_date','event_type']).any()
        released[key] = {(event.event_date, event.event_type): event for event in entries.itertuples()}
    assert all(raw.at[(pd.Timestamp(origins), row.source_symbol), 'close'] > 0 for row in anchor.values())
    shares, rights, checks, trace, disagreements = {}, [], [], [], []
    terminal_stop = None
    for day in calendar:
        this_check = check_marks.get(day, {})
        if day == fill_day:
            for key, (units, price, fee) in initial_fills.items():
                shares[key] = units
                cash -= units * price + fee
            assert cash >= 0
            assert {key: str(qty) for key, qty in shares.items()} == signal['after_trade']['positions']
        for key, row in anchor.items():
            if day < fill_day:
                continue
            index = (pd.Timestamp(day), row.source_symbol)
            if index not in raw.index or index in halts:
                terminal_stop = {'day': day, 'key': key, 'reason': 'no_documented_archive_close'}
                break
            observed = raw.loc[index]
            if not observed.close > 0:
                terminal_stop = {'day': day, 'key': key, 'reason': 'ambiguous_or_invalid_archive_close'}
                break
            split = released[key].get((day, 'splits'))
            if observed.stock_splits > 0 or split is not None:
                if split is None or not split.quantity_event_primary_verified or not abs(
                        float(split.provider_ratio) - observed.stock_splits) < 1e-7:
                    terminal_stop = {'day': day, 'key': key, 'reason': 'unconfirmed_share_basis'}
                    break
                ratio = D(str(split.provider_ratio))
                if day > fill_day:
                    shares[key] *= ratio
                scale[key] /= ratio
            distribution = released[key].get((day, 'dividends'))
            if day > fill_day and (observed.dividends > 0 or distribution is not None):
                if distribution is None or not distribution.cash_match or pd.isna(distribution.payment_date):
                    terminal_stop = {'day': day, 'key': key, 'reason': 'unconfirmed_cash_dividend'}
                    break
                total = shares[key] * D(str(distribution.cash_amount_independent))
                rights.append((distribution.payment_date, total))
            floating = quote(D(str(observed.close)) * scale[key])
            references = {k: a for k, a in {'dated_signal': this_check.get(key),
                                             'recorded_fill': actual_fills.get((day, key))}.items() if a is not None}
            for reason, mark in references.items():
                error = abs(mark - floating)
                checks.append((reason, error))
                if error > CENTS:
                    disagreements.append({'day': day, 'key': key, 'kind': reason, 'price_error_usd': str(error)})
                    terminal_stop = {'day': day, 'key': key, 'reason': 'nominal_price_crosscheck_failed'}
                    break
            if terminal_stop:
                break
        if terminal_stop:
            break
        due = [amount for payable, amount in rights if payable <= day]
        cash += sum(due, D(0))
        rights = [(payable, amount) for payable, amount in rights if payable > day]
        value = D(0)
        if shares:
            value = sum(units * quote(D(str(raw.at[(pd.Timestamp(day), anchor[key].source_symbol),'close'])) * scale[key])
                        for key, units in shares.items())
        receivable = sum((amount for _, amount in rights), D(0))
        nav = cash + value + receivable
        trace.append({'date': day, 'cash': cash, 'marked_positions': value, 'receivables': receivable, 'nav': nav})
    actual = {row['date']: D(row['nav_usd']) for row in case['daily_common']}
    assert trace[0]['nav'] == actual[origins]
    if trace[-1]['date'] >= fill_day:
        # Entry costs and the observed purchase values must agree exactly with the adaptive book.
        initial_value = sum(qty * price for qty, price, _ in initial_fills.values())
        assert trace[1]['nav'] == actual[fill_day] and trace[1]['marked_positions'] == initial_value
    day = trace[-1]['date']
    result = {'initial_fill_day': fill_day, 'initial_fills': len(initial_fills), 'common_marks': len(trace),
              'completed': day == calendar[-1], 'last_common_mark': day, 'first_stop': terminal_stop,
              'initial_orders': dict(case['orders_common'])[origins],
              'initial_fills_receipt': sha256(json.dumps(original, separators=(',', ':')).encode()).hexdigest(),
              'frozen_nav_usd': str(trace[-1]['nav']), 'live_nav_usd': str(actual[day]),
              'frozen_minus_live_nav_usd': str(trace[-1]['nav'] - actual[day]),
              'frozen_drawdown_fraction': str(prefix_and_maxdraw([r['nav'] for r in trace])),
              'live_drawdown_fraction': str(prefix_and_maxdraw([actual[r['date']] for r in trace])),
              'price_checks_by_reference': {kind: sum(item[0]==kind for item in checks) for kind, _ in checks},
              'maximum_price_crosscheck_error_usd': str(max((value for _, value in checks), default=D(0))),
              'prices_crosscheck_over_cent': disagreements}
    return result, trace


def run(paths):
    outcomes = {}
    books = load_books(paths)
    all_signals = pd.read_parquet(paths['marks'], filters=[('signal_date','>=',pd.Timestamp('2017-03-31')),
                                                          ('signal_date','<=',pd.Timestamp('2020-12-30'))])
    usable = all_signals[all_signals.nominal_mark_admitted]
    events = pd.read_csv(paths['events'], dtype={'payment_date': str, 'event_date': str})
    halts = pd.read_csv(paths['halts'], usecols=['date','ticker'], parse_dates=['date'])
    halt_pairs = set(map(tuple, halts[['date','ticker']].to_numpy()))
    published = json.loads(paths['previous'].read_text())['data']
    for book, key in books.items():
        origin = ORIGINS[book]
        calendar = [row['date'] for row in key['cash']['daily_common'][:253]]
        assert len(calendar) == 253 and calendar[0] == origin
        signal = usable.loc[usable.signal_date.eq(pd.Timestamp(origin))].set_index('security_id', verify_integrity=True)
        first_bought = {k for m in METHODS for d, k, *_ in key[m]['fills_common']
                        if d == key[m]['decisions'][origin]['after_trade']['execution_session']}
        names = list(signal.loc[sorted(first_bought)].source_symbol)
        raw = pd.read_parquet(paths['archive'], columns=['date','ticker','close','dividends','stock_splits','source'],
                              filters=[('date','>=',pd.Timestamp(origin)),('date','<=',pd.Timestamp(calendar[-1])),
                                       ('ticker','in',names)])
        raw = raw.loc[raw.source.isin(SOURCES)].set_index(['date','ticker'], verify_integrity=True).sort_index()
        window = usable[usable.signal_date.between(pd.Timestamp(origin), pd.Timestamp(calendar[-1])) &
                        usable.security_id.isin(first_bought)]
        mark_checks = {str(d.date()): {row.security_id: quote(row.close_nominal_candidate_usd) for row in data.itertuples()}
                       for d, data in window.groupby('signal_date')}
        events_in_window = events.loc[events.event_date.between(origin,calendar[-1])]
        reports = {}
        for method in METHODS:
            report, trace = freeze(key[method], calendar, raw, events_in_window, signal, mark_checks, origin, halt_pairs)
            if book == 'year_end':
                lookup = next((x for x in trace if x['date']==published[method]['last_common_mark']),None)
                previous_nav = D(published[method]['fixed_nav_usd'])
                report['difference_from_published_frozen_prefix_usd'] = None if lookup is None else str(lookup['nav'] - previous_nav)
                report['cash_difference_from_published_stop_state_usd'] = None if lookup is None else str(
                    lookup['cash'] - D(published[method]['fixed_first_stop']['state_at_stop']['cash_including_unsettled_usd']))
            reports[method] = report
        outcomes[origin] = {'terminal': calendar[-1], 'methods': reports}
        if book == 'year_end':
            outcomes[origin]['apple'] = inspect_apple(paths,raw,calendar)
    return {'scope':'Valuation-only archival continuation and exact common initial fills. Adaptive remains the original M03 conditional book.',
            'base':'47a73a817fb31bcba484c424687fc47ce0f21924','outcomes':outcomes,
            'provenance': {name:{'repo_path': FILES[name], 'sha256': sha256(path.read_bytes()).hexdigest()}
                           for name,path in paths.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--inputs',type=Path,default=HERE/'inputs')
    parser.add_argument('--output',type=Path,default=HERE/'h30_result.json')
    parser.add_argument('--check',action='store_true')
    args = parser.parse_args()
    with localcontext() as dec:
        dec.prec = 40
        result = run({name:resolve(args.root,args.inputs,name) for name in FILES})
    rendered = json.dumps(result,indent=2)+'\n'
    if args.check:
        assert args.output.read_text()==rendered
    else:
        args.output.write_text(rendered)
    for origin,tape in result['outcomes'].items():
        for key, v in tape['methods'].items():
            print(origin,key,v['common_marks'],v['first_stop'],v['frozen_minus_live_nav_usd'],
                  v['maximum_price_crosscheck_error_usd'], v.get('difference_from_published_frozen_prefix_usd'))


if __name__=='__main__':
    main()
