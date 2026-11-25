"""Transport H43/H48 terminal packet-risk rules to the early M03 snapshots."""

from argparse import ArgumentParser
from collections import Counter
from decimal import Decimal as D, localcontext
from hashlib import sha256
import gzip
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
PROTOCOL = HERE / 'protocol.json'
FEE = D('0.0003')
NOMINAL_TICK = .0100001
METHODS = ('kelly', 'markowitz')
CALIBRATION_DATES = 8
SOURCE_NAMES = {'yahoo', 'tiingo', 'crsp', 'kaggle', 'wiki'}
PATHS = {
    'archive': '.research_work/long_history/prices/johnbrick_prices.parquet',
    'halts': '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv',
    'sessions': 'data/release_v1/market_inputs/sessions.csv',
    'holding_edition': 'research/completion/m03_long_common/holding_edition.json.gz',
    'marks': 'research/stage_close/s04_causal/nominal_signal_marks.parquet',
    'windows': 'research/data_foundation/s02_daily/development_signal_windows.parquet',
    'admissions': 'research/data_foundation/s02/admissions.parquet',
}


def existing(*paths):
    return next((path for path in paths if path.exists()), paths[0])


def released(root, local, path):
    return existing(root / path, local / Path(path).name)


def digest(path):
    h = sha256()
    with path.open('rb') as stream:
        for piece in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(piece)
    return h.hexdigest()


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()


def before(observed, cutoff):
    return pd.to_datetime(observed, format='mixed', utc=True).le(cutoff)


def read_inputs(paths):
    raw = json.loads(gzip.decompress(paths['holding_edition'].read_bytes()))
    books = {method: raw['methods'][method] for method in METHODS}
    signals = tuple(books['kelly']['decisions'])
    assert len(signals) == 25 and signals[0] == '2017-03-31' and signals[-1] == '2019-03-29'
    assert all(tuple(book['decisions']) == signals for book in books.values())
    # Materialize only fields known at the point of submission.
    orders = {name: dict(book['orders_common']) for name, book in books.items()}
    snapshots = {}
    for signal in signals:
        snapshots[signal] = {}
        for name, book in books.items():
            decision = book['decisions'][signal]
            holdings = {k: D(q) for k, q in decision['signal_positions'].items() if D(q)}
            listed = [(key, D(shares), D(limit)) for key, shares, limit in orders[name][signal]]
            assert all(shares > 0 for shares in holdings.values())
            snapshots[signal][name] = (holdings, listed, D(decision['signal_nav_usd']),
                                       D(decision['settled_cash_on_signal_usd']))
    cut = [('signal_date', '>=', pd.Timestamp(signals[0])), ('signal_date', '<=', pd.Timestamp(signals[-1]))]
    calendar = pd.read_csv(paths['sessions'], parse_dates=['session_date']).set_index('session_date')
    calendar['daily_bar_available_at_utc'] = pd.to_datetime(calendar.daily_bar_available_at_utc, utc=True)
    calendar['monthly_signal_at_utc'] = pd.to_datetime(calendar.monthly_signal_at_utc, utc=True)
    assert calendar.index.is_unique and calendar.index.is_monotonic_increasing
    first = calendar.index[calendar.index <= pd.Timestamp(signals[0])][-253]
    admissions = pd.read_parquet(paths['admissions'], filters=cut)
    windows = pd.read_parquet(paths['windows'], filters=cut)
    cols = ['signal_date', 'security_id', 'signal_at_utc', 'source_symbol', 'membership_accession',
            'nominal_mark_admitted', 'latest_anchor_published_at_utc', 'close_nominal_candidate_usd',
            'provider_to_nominal_scale']
    marks = pd.read_parquet(paths['marks'], columns=cols, filters=cut)
    dates = ['signal_date', 'security_id']
    eligible = admissions.merge(windows, on=[*dates, 'provider_ticker'], validate='1:1')
    eligible = eligible.merge(marks[marks.nominal_mark_admitted], on=dates, validate='1:1',
                              suffixes=('', '_s04'))
    identity = eligible.provider_ticker.eq(eligible.source_symbol)
    membership = eligible.membership_accession.eq(eligible.membership_accession_s04)
    cutoff = eligible.signal_date.map(calendar.monthly_signal_at_utc)
    expected_clock = pd.to_datetime(eligible.signal_at_utc, utc=True).eq(cutoff)
    expected_mark_clock = pd.to_datetime(eligible.signal_at_utc_s04, utc=True).eq(cutoff)
    known = pd.Series(True, index=eligible.index)
    for column in ('ticker_known_at_utc', 'cusip_known_at_utc',
                   'membership_available_at_utc', 'latest_anchor_published_at_utc'):
        known &= before(eligible[column], cutoff)
    valid_nominal = np.isfinite(eligible.close_nominal_candidate_usd) & eligible.close_nominal_candidate_usd.gt(0)
    valid_scale = np.isfinite(eligible.provider_to_nominal_scale) & eligible.provider_to_nominal_scale.gt(0)
    clean = eligible[identity & membership & expected_clock & expected_mark_clock & known & valid_nominal & valid_scale]
    left_out = eligible.shape[0] - clean.shape[0]
    ref = pd.read_parquet(paths['archive'], columns=['date', 'ticker', 'close', 'adj_close', 'source'],
                          filters=[('date', '>=', first), ('date', '<=', pd.Timestamp(signals[-1])),
                                   ('ticker', 'in', sorted(set(clean.provider_ticker)))])
    valid = ref.source.isin(SOURCE_NAMES) & ref.date.isin(calendar.index)
    for column in ('close', 'adj_close'):
        valid &= np.isfinite(ref[column]) & ref[column].gt(0)
    ref = ref[valid]
    flags = pd.read_csv(paths['halts'], usecols=['date', 'ticker'], parse_dates=['date']).drop_duplicates()
    ref = ref.merge(flags.assign(halt=True), on=['date', 'ticker'], how='left', validate='1:1')
    ref = ref[ref.halt.isna()]
    panel = {column: ref.pivot(index='date', columns='ticker', values=column)
             for column in ('close', 'adj_close', 'source')}
    return snapshots, clean, calendar, panel, int(left_out)


def select_donors(eligible, calendar, panel, signal):
    day = pd.Timestamp(signal)
    dates = calendar.index[calendar.index <= day][-253:]
    assert len(dates) == 253 and dates[-1] == day
    assert calendar.loc[dates, 'daily_bar_available_at_utc'].le(calendar.at[day, 'monthly_signal_at_utc']).all()
    roster = eligible.loc[eligible.signal_date.eq(day) & eligible.first_session.le(dates[0])]
    roster = roster.sort_values('security_id')
    assert roster.security_id.is_unique and roster.provider_ticker.is_unique
    adjusted = panel['adj_close'].reindex(index=dates, columns=roster.provider_ticker)
    vendor = panel['source'].reindex(index=dates, columns=roster.provider_ticker)
    raw = panel['close'].reindex(index=dates, columns=roster.provider_ticker)
    complete = adjusted.notna().all() & raw.notna().all() & vendor.nunique().eq(1)
    computed_anchor = np.round(raw.iloc[-1].to_numpy() * roster.provider_to_nominal_scale.to_numpy(), 2)
    difference = abs(computed_anchor - roster.close_nominal_candidate_usd.to_numpy())
    matches = np.isfinite(difference) & (difference <= NOMINAL_TICK)
    keep = complete.to_numpy() & matches
    donors = roster[keep]
    names = tuple(donors.security_id)
    marks = {key: D(str(price)) for key, price in
             zip(donors.security_id, donors.close_nominal_candidate_usd, strict=True)}
    history = adjusted.loc[:, donors.provider_ticker].to_numpy()
    results = {
        'past_window_begin': dates[0].date().isoformat(),
        'past_window_end': day.date().isoformat(),
        'matched_donors': len(donors),
        'window_eligible_donors': len(roster),
        'past_bars_incomplete_or_mixed': int((~complete).sum()),
        'fully_quoted_anchors_outside_one_cent': int((complete.to_numpy() & ~matches).sum()),
        'maximum_matched_anchor_difference_usd': float(difference[keep].max()) if len(names) else None,
        'roster_sha256': sha256('\n'.join(names).encode()).hexdigest(),
    }
    return names, marks, history, results


def packet_inputs(snapshots, route, names, marks):
    packets = {}
    for name, (held, orders, nav, cash) in snapshots.items():
        try:
            route.normalize(held, orders, nav, cash, FEE)
        except ValueError as error:
            packets[name] = ({'status': 'unsupported_order_structure', 'reason': str(error)}, None)
            continue
        needed = held.keys() | {key for key, _, _ in orders}
        missing = sorted(needed - marks.keys())
        row = {'status': 'scored', 'nav_usd': str(nav), 'settled_cash_usd': str(cash),
               'proposed_orders': len(orders), 'positive_original_orders': sum(q > 0 for _, q, _ in orders)}
        if missing:
            packets[name] = ({**row, 'status': 'unsupported_input', 'unavailable_issue_ids': missing}, None)
            continue
        packet = route.dispatch_packet(orders, cash, FEE)
        try:
            packet = route.add_risk_state(packet, held, orders, marks, nav, FEE, names)
        except ValueError as error:
            packets[name] = ({**row, 'status': 'unsupported_nominal_limit', 'reason': str(error)}, None)
            continue
        packets[name] = (row, packet)
    return packets


def scores(draws, packet, fractions, h43, h32):
    result = {profile: {} for profile in h32.PROFILES}
    for law, scenarios in draws.items():
        held, additions = h43.payoff_terms(packet, scenarios)
        losses = {ratio: h43.envelope(held, additions, fraction) for ratio, fraction in fractions.items()}
        assert np.max(held - losses['0.00']) < 2e-12
        assert all(np.max(loss - losses['1.00']) < 2e-12 for loss in losses.values())
        for profile, (coverage, cap) in h32.PROFILES.items():
            result[profile][law] = {
                'held_only': h32.stats(held, coverage, cap),
                **{ratio: h32.stats(loss, coverage, cap) for ratio, loss in losses.items()},
            }
    return result


def all_pass(scores_by_law, mode):
    return all(stats[mode]['passes'] for stats in scores_by_law.values())


def selection(scoring, grid):
    return {profile: {
        'joint': next((ratio for ratio in reversed(grid) if all_pass(laws, ratio)), None),
        'centered_21': next((ratio for ratio in reversed(grid) if laws['centered_21'][ratio]['passes']), None),
    } for profile, laws in scoring.items()}


def ratios_packet(packet, grid, h43, h38):
    if len(packet['orders']):
        return h43.fixed_dispatches(packet, grid, h38)[0]
    return {ratio: (np.empty(0), {'buy_reservation_at_limits_usd': '0', 'buy_shares': 0,
                                 'buy_orders': 0, 'sell_orders': 0, 'orders_whole_lots': {}}) for ratio in grid}


def is_scored(row):
    return row['status'] == 'scored'


def submitted(row, config, mode):
    if mode.startswith('fixed_'):
        return mode.removeprefix('fixed_')
    return row['selected'][config][mode] or '0.00'


def fraction(row, ratio):
    return D(row['dispatch'][ratio]['buy_reservation_at_limits_usd']) / D(row['nav_usd'])


def fixed_match(rows, profiles, grid):
    fits = {}
    for method in METHODS:
        calibration = [row for row in rows if row['method'] == method and row['split'] == 'calibration' and is_scored(row)]
        fits[method] = {}
        for profile in profiles:
            target = sum((fraction(row, submitted(row, profile, 'joint')) for row in calibration), D(0))
            candidates = {ratio: sum((fraction(row, ratio) for row in calibration), D(0)) for ratio in grid}
            chosen = min(grid, key=lambda ratio: (abs(candidates[ratio] - target), D(ratio)))
            fits[method][profile] = {'ratio': chosen, 'calibration_packets': len(calibration),
                                     'joint_proposed_nav_units': str(target),
                                     'fixed_proposed_nav_units': str(candidates[chosen])}
    return fits


def matrix_summary(rows, methods, profiles, grid, matched):
    variants = ('joint', 'centered_21', *(f'fixed_{ratio}' for ratio in grid), 'calibrated_fixed')
    overall = {}
    for split in ('all', 'calibration', 'comparison'):
        subset = [row for row in rows if split == 'all' or row['split'] == split]
        for method in (*methods, 'both'):
            cohort = [row for row in subset if method in ('both', row['method'])]
            scored = [row for row in cohort if is_scored(row)]
            both = sum(row['positive_original_orders'] > 0 for row in scored)
            totals = {'all_packets': len(cohort), 'scored_packets': len(scored),
                      'all_dates': len({row['signal'] for row in cohort}),
                      'scored_dates': len({row['signal'] for row in scored}),
                      'scored_with_original_positive_buys': both,
                      'unsupported_statuses': dict(Counter(row['status'] for row in cohort if not is_scored(row))),
                      'profiles': {}}
            for profile in profiles:
                config = {}
                for mode in variants:
                    proposed, accepted, accepted_dates = [], [], set()
                    refused, rescues, conditioned_failures = [], [], []
                    passing_packets = 0
                    by_law = Counter()
                    for row in scored:
                        spec = f"fixed_{matched[row['method']][profile]['ratio']}" if mode == 'calibrated_fixed' else mode
                        ratio = submitted(row, profile, spec)
                        shares = fraction(row, ratio)
                        proposed.append(shares)
                        laws = row['validation'][profile]
                        passes = all_pass(laws, ratio)
                        design_selected = spec not in ('joint', 'centered_21') or row['selected'][profile][spec] is not None
                        if not design_selected:
                            refused.append(row)
                        elif not passes:
                            conditioned_failures.append(row)
                        if passes:
                            passing_packets += 1
                            accepted_dates.add(row['signal'])
                            if shares:
                                accepted.append((row, shares))
                                if not all_pass(laws, '1.00'):
                                    rescues.append(row)
                        for law, scores_by_ratio in laws.items():
                            by_law[law] += scores_by_ratio[ratio]['passes']
                    def packets(values):
                        return [f"{row['signal']}:{row['method']}" for row in values]
                    config[mode] = {
                        'design_choices': len(scored) - len(refused), 'no_feasible_design': len(refused),
                        'validation_pass': passing_packets,
                        'validation_pass_dates': len(accepted_dates),
                        'zero_buy_packets': sum(not reserve for reserve in proposed),
                        'validation_positive': len(accepted),
                        'validation_positive_dates': len({row['signal'] for row, _ in accepted}),
                        'positive_rescue_count': len(rescues),
                        'positive_rescues': packets(rescues),
                        'proposed_nav_units': str(sum(proposed, D(0))),
                        'certified_positive_nav_units': str(sum((v for _, v in accepted), D(0))),
                        'selected_design_failures_all_laws': packets(conditioned_failures) if mode in ('joint', 'centered_21') else [],
                        'pass_per_law': dict(by_law),
                    }
                totals['profiles'][profile] = config
            overall[f'{split}:{method}'] = totals
    return overall


def archive_context(root):
    return existing(WORK / 'round2', root / 'research/algorithm_growth/round2')


def experiment(args):
    root, local = args.repository, args.inputs
    base = root / 'research/algorithm_growth'
    route_path = existing(WORK / 'round4_route/route.py', base / 'round4/route/route.py')
    sys.path.insert(0, str(route_path.parent))
    import route
    paths = {key: released(root, local, path) for key, path in PATHS.items()}
    paths['archive'] = released(args.market_root, local, PATHS['archive'])
    paths['halts'] = released(args.market_root, local, PATHS['halts'])
    h45_file = existing(WORK / 'round4_robust/run.py', base / 'round4/robust/run.py')
    h43_file = existing(WORK / 'round3_routing/run.py', base / 'round3/routing/run.py')
    h38_file = existing(WORK / 'round3_risk/run.py', base / 'round3/risk/run.py')
    h32_file = archive_context(root) / 'risk/risk_h32.py'
    h43 = route.load_module('h52_h43', h43_file)
    h38 = route.load_module('h52_h38', h38_file)
    h32 = route.load_module('h52_h32', h32_file)
    h45 = route.load_module('h52_h45', h45_file)
    settings = h45_file.with_name('protocol.json')
    h45_plan = json.loads(settings.read_text())
    laws = h45_plan['laws']
    grid = tuple(h45_plan['grid'])
    randomization = {**h45_plan['randomization'], 'design_seed_base': 520101,
                     'validation_seed_base': 520102, 'law_stride': 1000000}
    data, eligible, calendar, panel, excluded = read_inputs(paths)
    rows, ready, rosters = [], {}, {}
    seeds = {}
    with threadpool_limits(limits=1), localcontext() as ctx:
        ctx.prec = 40
        for i, (signal, snapshots) in enumerate(data.items()):
            names, marks, history, rosters[signal] = select_donors(eligible, calendar, panel, signal)
            state = {'rank': i, 'blocks': {width: h45.blocks(history, width)
                                             for width in {law['block_sessions'] for law in laws}}}
            designs, seeds[signal] = h45.laws_for_split(state, laws, randomization, 'design')
            cases = packet_inputs(snapshots, route, names, marks)
            todo = []
            for method, (row, packet) in cases.items():
                row.update({'signal': signal, 'method': method,
                            'split': 'calibration' if i < CALIBRATION_DATES else 'comparison'})
                rows.append(row)
                if packet is None:
                    continue
                dispatches = ratios_packet(packet, grid, h43, h38)
                fractions = {ratio: limit for ratio, (limit, _) in dispatches.items()}
                row['dispatch'] = {ratio: meta for ratio, (_, meta) in dispatches.items()}
                row['design'] = scores(designs, packet, fractions, h43, h32)
                row['selected'] = selection(row['design'], grid)
                todo.append((row, packet, fractions))
            ready[signal] = state, todo
        matched = fixed_match(rows, h32.PROFILES, grid)
        design_summary = [{key: row.get(key) for key in ('signal', 'method', 'status', 'selected', 'dispatch')}
                          for row in rows]
        frozen = sha256(json_bytes({'selected': design_summary, 'matched_fixed': matched, 'seeds': seeds})).hexdigest()
        initial_draws = {v['seed'] for batch in seeds.values() for v in batch.values()}
        later_draws = set()
        validation_seeds = {}
        for signal, (state, packets) in ready.items():
            paths_by_law, validation_seeds[signal] = h45.laws_for_split(state, laws, randomization, 'validation')
            later_draws.update(v['seed'] for v in validation_seeds[signal].values())
            for row, packet, fractions in packets:
                row['validation'] = scores(paths_by_law, packet, fractions, h43, h32)
        assert len(initial_draws) == len(later_draws) == 75 and initial_draws.isdisjoint(later_draws)
        assert len(rows) == 50
        summary = {
            'study': 'H52', 'matched_fixed': matched, 'rosters': rosters,
            'excluded_pre_signal_or_mark_mismatch_rows': excluded,
            'design_hash': frozen, 'results': matrix_summary(rows, METHODS, h32.PROFILES, grid, matched),
            'sha256': {key: digest(path) for key, path in {
                **paths, 'H52_protocol': PROTOCOL, 'H52_runner': Path(__file__), 'H44_route': route_path,
                'H45_laws': h45_file, 'H45_protocol': settings, 'H43_routing': h43_file,
                'H38_dispatch': h38_file, 'H32_risk': h32_file,
            }.items()},
        }
    return summary, {**summary, 'design_draws': seeds, 'validation_draws': validation_seeds, 'packets': rows}


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--repository', type=Path, default=WORK / 'archive_root')
    p.add_argument('--market-root', type=Path, default=WORK / 'archive_root')
    p.add_argument('--inputs', type=Path, default=WORK / 'hyp_risk/inputs')
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    summary, full = experiment(args)
    for file, content in ((HERE / 'summary.json', json_bytes(summary)),
                          (HERE / 'result.json.gz', gzip.compress(json_bytes(full), mtime=0))):
        if args.check:
            assert file.read_bytes() == content, file
        else:
            file.write_bytes(content)
    for partition in ('all:both', 'comparison:both'):
        outcomes = summary['results'][partition]
        print(partition, outcomes['scored_packets'], outcomes['unsupported_statuses'])
        for profile, controls in outcomes['profiles'].items():
            print(profile, {key: (item['validation_positive'], item['validation_pass']) for key, item in controls.items()})


if __name__ == '__main__':
    main()
