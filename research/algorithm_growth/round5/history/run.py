"""Long-cohort paired comparison of live cash order routing with fixed targets."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D, localcontext
from functools import lru_cache
import gzip
from hashlib import file_digest
import json
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
FIRST = pd.Timestamp('2017-03-31')
LAST = pd.Timestamp('2019-04-01')
CALIBRATION = date(2017, 10, 2)
BOOK_HASH = 'cda3ab071d8091688673f5c8bcde7f13824492dc5e4c1a221445f121890e7fcd'
ORIGINAL = ('kelly', 'markowitz')
FIXED = ('0.00', '0.25', '0.50', '0.75', '1.00')
JOINT = 'joint_h45'


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def archive(args):
    assert digest(args.book) == BOOK_HASH
    with gzip.open(args.book) as source:
        return json.load(source)


def base_tape(args, modules):
    import reconstruct
    from nominal_paths import bridge_events

    raw = args.root / '.research_work/long_history'
    candidate = reconstruct.candidate_paths
    latest = {}

    def candidate_paths(signals, groups, calendar, panel, existing):
        release = pd.read_csv(args.inputs / 'events.csv.gz', low_memory=False, parse_dates=['event_date'])
        expanded, receipt = bridge_events(signals, groups, panel, existing, release)
        marks, metrics = candidate(signals, groups, calendar, panel, expanded)
        marks = marks.merge(expanded[['signal_date', 'security_id', 'date', 'event_type']],
                            on=['signal_date', 'security_id', 'date'], how='left', validate='one_to_one')
        latest.update(receipt)
        return marks, metrics

    with patch.object(reconstruct, 'FIRST', FIRST), patch.object(reconstruct, 'LAST', LAST), \
            patch.object(reconstruct, 'candidate_paths', candidate_paths):
        tape, diagnostics = reconstruct.build(
            archive=raw / 'prices/johnbrick_prices.parquet',
            halts=raw / 'universe/source/johnbrick_no_trade_days.csv',
            risk_inputs=args.inputs, market_inputs=args.market_inputs, trade_dates=args.trade_dates,
            overlay={'actions': []}, instrument=modules[2].Instrument)
    return tape, {**diagnostics, **latest}


def inputs_for_risk(args, signals, book):
    raw = args.root / '.research_work/long_history'
    cal = pd.read_csv(args.inputs / 'sessions.csv', parse_dates=['session_date'])
    cal = cal.set_index('session_date').sort_index()
    session_date = cal.index
    first_past = session_date[session_date <= FIRST][-253]
    use = [('signal_date', '>=', FIRST), ('signal_date', '<', LAST)]
    admission = pd.read_parquet(args.inputs / 'admissions.parquet', filters=use)
    eligible = admission.merge(pd.read_parquet(args.inputs / 'development_signal_windows.parquet', filters=use),
                               on=['signal_date', 'security_id', 'provider_ticker'], validate='one_to_one')
    nominal = pd.read_parquet(args.inputs / 'nominal_signal_marks.parquet', filters=use)
    nominal = nominal.loc[nominal.nominal_mark_admitted,
                          ['signal_date', 'security_id', 'source_symbol', 'latest_anchor_published_at_utc']]
    eligible = eligible.merge(nominal, on=['signal_date', 'security_id'], validate='one_to_one')
    eligible = eligible.loc[eligible.source_symbol.eq(eligible.provider_ticker)]
    for known in ('membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc',
                  'latest_anchor_published_at_utc'):
        eligible = eligible.loc[pd.to_datetime(eligible[known], utc=True, format='mixed') <= eligible.signal_at_utc]
    provider = set(eligible.provider_ticker)
    prices = pd.read_parquet(raw / 'prices/johnbrick_prices.parquet',
                             columns=['date', 'ticker', 'close', 'adj_close', 'source'],
                             filters=[('date', '>=', first_past), ('date', '<', LAST), ('ticker', 'in', sorted(provider))])
    halted = pd.read_csv(raw / 'universe/source/johnbrick_no_trade_days.csv', usecols=['date', 'ticker'],
                        parse_dates=['date']).drop_duplicates()
    active = prices.merge(halted.assign(halt=True), on=['date', 'ticker'], how='left', validate='one_to_one')
    active = active.loc[active.halt.isna() & active.source.isin({'yahoo', 'tiingo', 'wiki', 'kaggle', 'crsp'})
                        & np.isfinite(active.close) & np.isfinite(active.adj_close)
                        & active.close.gt(0) & active.adj_close.gt(0)]
    wide = active.pivot(index='date', columns='ticker', values='adj_close')
    vendors = active.pivot(index='date', columns='ticker', values='source')
    published = pd.to_datetime(cal.daily_bar_available_at_utc, utc=True, format='mixed')
    past_inputs, coverage = {}, []
    for ordinal, day in enumerate(sorted(signals)):
        assert str(day) in book['coverage']
        stamp = pd.Timestamp(day)
        dates = session_date[session_date <= stamp][-253:]
        roster = eligible.loc[eligible.signal_date.eq(stamp) & eligible.first_session.le(dates[0])]
        if len(roster):
            assert published.loc[dates].max() <= roster.signal_at_utc.min()
        missing = roster.provider_ticker.duplicated(keep=False)
        roster = roster.loc[~missing].sort_values('security_id')
        bars = wide.reindex(index=dates, columns=roster.provider_ticker)
        complete = bars.notna().all() & vendors.reindex(index=dates, columns=bars.columns).nunique().eq(1)
        roster = roster.loc[roster.provider_ticker.isin(bars.columns[complete])]
        past_inputs[day] = tuple(roster.security_id), bars.loc[:, roster.provider_ticker].to_numpy()
        coverage.append({'signal': str(day), 'archived': book['coverage'][str(day)]['candidates_price_only'],
                         'scenario_assets': len(roster), 'seed_ordinal': 900 + ordinal})
    return past_inputs, coverage


def settings(args, tape):
    data = json.loads(args.settings.read_text())
    return {**data, 'first_session': str(FIRST.date()), 'last_session': str(LAST.date()),
            'last_signal': str(max(tape[2]))}


def fixed_targets(book, signals):
    return {day: book['decisions'][str(day)]['target_weight_after_gate'] for day in signals}


def numeric_orders(rows, fill):
    if fill:
        return [(day, issue, D(qty), D(price), D(fee)) for day, issue, qty, price, fee in rows]
    return [(day, [(issue, D(qty), D(limit)) for issue, qty, limit in batch]) for day, batch in rows]


def numeric_daily(rows):
    fields = ('nav_usd', 'settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd',
              'marked_positions_usd')
    # The older report prints derived drawdowns with 50 digits, the new kernel uses 40.
    return [{**r, **{k: D(r[k]) for k in fields}, 'drawdown': D(r['drawdown']).quantize(D('1e-33'))} for r in rows]


def parity(actual, expected, end, max_signal):
    index_and_transform = {
        'orders_common': (lambda x: x[0], lambda r: numeric_orders(r, False), min(end, max_signal)),
        'fills_common': (lambda x: x[0], lambda r: numeric_orders(r, True), end),
        'daily_common': (lambda x: x['date'], numeric_daily, end),
    }
    result = {}
    for field, (stamp, convert, cutoff) in index_and_transform.items():
        a = convert([r for r in actual[field] if stamp(r) <= str(cutoff)])
        b = convert([r for r in expected[field] if stamp(r) <= str(cutoff)])
        first = next((i for i, (live, ref) in enumerate(zip(a, b)) if live != ref), min(len(a), len(b)))
        result[field] = {'actual_rows': len(a), 'archive_rows': len(b), 'equal': a == b}
        if a != b:
            result[field].update(first_difference=first, actual=a[first:first+1], archive=b[first:first+1])
    return result


def monetary(daily, fills, days, *, exclude_fills_on=None):
    rows = [r for r in daily if r['date'] in days]
    peak, dd = D(0), D(0)
    invested = D(0)
    for row in rows:
        nav = row['nav_usd']
        invested += row['marked_positions_usd'] / nav
        peak = max(peak, nav)
        dd = max(dd, 1 - nav / peak)
    fee = sum((f for day, _, _, _, f in fills if day in days and day != exclude_fills_on), D(0))
    volume = sum((abs(qty) * px for day, _, qty, px, _ in fills if day in days and day != exclude_fills_on), D(0))
    return {'n': len(rows), 'start_usd': str(rows[0]['nav_usd']), 'end_usd': str(rows[-1]['nav_usd']),
            'net_return': str(rows[-1]['nav_usd'] / rows[0]['nav_usd'] - 1),
            'mean_marked_equity_fraction': str(invested / len(rows)), 'segment_drawdown': str(dd),
            'fees': str(fee), 'turnover': str(volume)}


def summarize(comparisons, all_common, schedules):
    if CALIBRATION not in all_common:
        return {'compared': False, 'reason': 'no_complete_calibration_segment'}
    development = {day for day in all_common if day <= CALIBRATION}
    evaluation = {day for day in all_common if day >= CALIBRATION}
    intervals = [(date.fromisoformat(start), date.fromisoformat(end)) for start, end in schedules]
    evaluation_months = sum(start in evaluation and end in evaluation for start, end in intervals)
    if evaluation_months < 6:
        return {'compared': False, 'reason': 'fewer_than_six_evaluation_intervals', 'evaluation_months': evaluation_months}
    profiles = {}
    for method, branches in comparisons.items():
        by_mode = {}
        for mode, (book, _) in branches.items():
            trace, _, daily = book
            by_mode[mode] = {'full': monetary(daily, trace[2], all_common),
                             'calibration': monetary(daily, trace[2], development),
                             'evaluation': monetary(daily, trace[2], evaluation, exclude_fills_on=CALIBRATION)}
        ref = D(by_mode[JOINT]['calibration']['mean_marked_equity_fraction'])
        chosen = min(FIXED[1:], key=lambda x: (
            abs(D(by_mode[x]['calibration']['mean_marked_equity_fraction']) - ref), D(x)))
        profiles[method] = {'exposure_matched_fixed_ratio': chosen, 'outcomes': by_mode}
    return {'compared': True, 'calibration_end': str(CALIBRATION), 'evaluation_months': evaluation_months,
            'methods': profiles}


def setup(args):
    integrations = args.previous
    if (integrations / 'replay').is_dir():
        folders = [integrations / name for name in ('replay', 'route', 'market', 'joint', 'comparators')]
        h43 = integrations.parent / 'round3/routing/run.py'
        h38 = integrations.parent / 'round3/risk/run.py'
        h32 = integrations.parent / 'round2/risk/risk_h32.py'
        robust = integrations / 'robust'
    else:
        folders = [integrations / ('round4_' + name) for name in ('replay', 'route', 'market', 'joint', 'comparators')]
        h43, h38 = [integrations / path for path in ('round3_routing/run.py', 'round3_risk/run.py')]
        h32 = integrations / 'round2/risk/risk_h32.py'
        robust = integrations / 'round4_robust'
    sys.path[:0] = [str(p.resolve()) for p in [*folders, args.overlays]]
    return h43, h38, h32, robust


def main_run(args):
    dependencies = setup(args)
    import harness
    from joint_router import JointRiskRouter
    from bench import StaticRouter

    book = archive(args)
    modules = harness.fixture_modules(args.repository)
    tape, metrics = base_tape(args, modules)
    rights, evidence = None, {}
    if not args.without_overlays:
        import overlays
        tape, rights, evidence = overlays.apply(tape, module_set=modules, archive_root=args.root,
                                                 event_book=book, evidence_dir=args.overlay_inputs)
    config = settings(args, tape)
    verified, stops, originals = {}, {}, {}
    for method in ORIGINAL:
        native = book['methods'][method]
        initial, _ = harness.run_fixed(tape, config, method, fixed_targets(native, tape[2]),
                                       module_set=modules, rights=rights)
        last = initial[2][-1]['date']
        verified[method] = parity(harness.archive_fields(initial), native, last, max(tape[2]))
        stops[method] = initial[0][0]['unknown']
        originals[method] = initial
        print(method, last, stops[method], {name: a['equal'] for name, a in verified[method].items()}, flush=True)
    headers = {'tested': 'H51', 'mode': 'native_overlays' if rights else 'base_tape_diagnostic',
               'market': metrics, 'overlay_evidence': evidence, 'original_parity': verified, 'original_stops': stops,
               'provenance': {'source_book': digest(args.book), 'protocol': digest(HERE / 'protocol.json'),
                              'runner': digest(Path(__file__))}}
    if args.baseline_only or not all(a['equal'] for p in verified.values() for a in p.values()):
        return headers
    h43, h38, h32, robust = dependencies
    joint = JointRiskRouter(h43=h43, h38=h38, h32=h32, robust=robust)
    static = StaticRouter(joint)
    windows, support = inputs_for_risk(args, tape[2], book)
    ordinals = {date.fromisoformat(r['signal']): r['seed_ordinal'] for r in support}
    @lru_cache(maxsize=2)
    def law(day):
        names, closes = windows[day]
        offset = ordinals[day] * 100
        return joint.paths(names=names, history=closes, design_seed=430001 + offset,
                           validation_seed=430002 + offset) if names else None

    comparisons = {}
    for method in ORIGINAL:
        native = book['methods'][method]
        targets = fixed_targets(native, tape[2])
        branches = {}
        for mode in (*FIXED, JOINT):
            print(method, mode, 'running', flush=True)
            router = joint if mode == JOINT else static
            branches[mode] = harness.run_fixed(tape, config, method, targets, module_set=modules, rights=rights,
                                               mode=mode, router=router, law_by_date=law if mode == JOINT else lambda _: None)
        assert parity(harness.archive_fields(branches['1.00'][0]), native,
                      branches['1.00'][0][2][-1]['date'], max(tape[2])) == verified[method]
        comparisons[method] = branches
    all_common = set.intersection(*[{r['date'] for r in state[2]} for methods in comparisons.values()
                                     for state, _ in methods.values()])
    cash_summary = summarize(comparisons, all_common, book['completed_months_schedule'])
    risk = {method: {str(day): row['risk'] for day, row in arms[JOINT][1].items() if day in all_common}
            for method, arms in comparisons.items()}
    traces = {method: {mode: harness.archive_fields(state, max(all_common)) for mode, (state, _) in modes.items()}
              for method, modes in comparisons.items()}
    actual_stops = {method: {mode: state[0][0]['unknown'] for mode, (state, _) in modes.items()}
                    for method, modes in comparisons.items()}
    return {**headers, 'support': support, 'common_valuation': {'dates': len(all_common), 'last': str(max(all_common))},
            'monetary': cash_summary, 'joint_risk': risk, 'stops': actual_stops, 'traces': traces}


def run():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--repository', type=Path)
    p.add_argument('--root', type=Path, default=WORK / 'archive_root')
    p.add_argument('--inputs', type=Path, default=WORK / 'hyp_risk/inputs')
    p.add_argument('--market-inputs', type=Path, default=WORK / 'round4_market/inputs')
    p.add_argument('--book', type=Path, default=WORK / 'evidence/holding_edition.json.gz')
    p.add_argument('--trade-dates', type=Path, default=WORK / 'hyp_accounts/inputs/trade_dates.csv')
    p.add_argument('--settings', type=Path, default=WORK / 'round4_replay/cache/research/s04_joint_2020_r5/protocol.json')
    p.add_argument('--previous', type=Path, default=WORK)
    p.add_argument('--overlays', type=Path, default=WORK / 'round5_overlays')
    p.add_argument('--overlay-inputs', type=Path)
    p.add_argument('--baseline-only', action='store_true')
    p.add_argument('--without-overlays', action='store_true')
    p.add_argument('--output', type=Path, default=HERE / 'result.json.gz')
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    with threadpool_limits(limits=1), localcontext() as d:
        d.prec = 40
        out = main_run(args)
    raw = (json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False, default=str) + '\n').encode()
    payload = gzip.compress(raw, mtime=0) if args.output.suffix == '.gz' else raw
    if args.check:
        assert args.output.read_bytes() == payload
    else:
        args.output.write_bytes(payload)
    if 'monetary' in out:
        print(json.dumps(out['monetary'], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
