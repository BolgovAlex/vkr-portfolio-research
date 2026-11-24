"""Replay the frozen M05 policies on supported fixed-roster 268-issue donor blocks."""

from argparse import ArgumentParser
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
import pandas as pd

from tools.s09 import m05_broad_source_audit as audit
from tools.s09 import m05_joint_tape as market
from tools.s09 import m05_policy_year as annual
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/m05_broad_feedback'
PROTOCOL = OUT / 'protocol.json'
SUPPLEMENT = ROOT / 'research/completion/m05_broad_cash_supplement'
COVERAGE = audit.OUT / 'coverage.csv'


@dataclass(frozen=True)
class WideTape(market.JointTape):
    unsupported_returns: np.ndarray

    def block_starts(self, width):
        candidates = super().block_starts(width)
        invalid = sliding_window_view(self.unsupported_returns, width).any(axis=1)
        return candidates[~invalid[candidates]]


def read_nominal_marks(names, calendar, origin):
    anchors = pd.read_parquet(audit.ANCHORS, filters=[('signal_date', '=', origin)])
    anchors = anchors.set_index('security_id', verify_integrity=True).loc[list(names)]
    assert anchors.nominal_mark_admitted.all() and anchors.v1_security_id.is_unique
    assert anchors.latest_anchor_published_at_utc.le(anchors.signal_at_utc).all()
    cutoff, = pd.to_datetime(anchors.signal_at_utc, utc=True).unique()
    provider = pd.read_parquet(audit.BARS, columns=[
        'date', 'security_id', 'source_symbol', 'source_kind', 'close_provider',
        'analytical_admitted', 'source_split_normalization_factor', 'volume', 'daily_bar_available_at_utc',
    ], filters=[
        ('date', '>=', str(calendar[0].date())), ('date', '<=', str(origin.date())),
        ('security_id', 'in', anchors.v1_security_id.tolist()),
    ]).rename(columns={'security_id': 'v1_security_id'})
    rows = provider.merge(anchors.reset_index(), on=['v1_security_id', 'source_symbol'], validate='many_to_one')
    assert len(rows) == len(names) * len(calendar) and rows.analytical_admitted.all()
    assert rows.source_kind.eq('yahoo_1d').all() and rows.volume.gt(0).all()
    assert pd.to_datetime(rows.daily_bar_available_at_utc, utc=True).le(cutoff).all()
    assert rows.groupby('security_id').source_split_normalization_factor.nunique().eq(1).all()
    np.testing.assert_allclose(rows.source_split_normalization_factor,
                               rows.provider_to_nominal_scale, rtol=0.0005, atol=0)
    rows['nominal_close'] = (rows.close_provider * rows.provider_to_nominal_scale).round(2)
    rows['date'] = pd.to_datetime(rows.date)
    prices = rows.pivot(index='date', columns='security_id', values='nominal_close').loc[calendar, list(names)]
    assert prices.gt(0).all().all()
    np.testing.assert_array_equal(prices.iloc[-1], anchors.close_nominal_candidate_usd)
    return prices


def read_cash(coverage, close_dates, exchange):
    terms = pd.read_csv(SUPPLEMENT / 'cash_events.csv', dtype=str, keep_default_na=False)
    census = pd.read_csv(audit.EVENTS, usecols=[
        'source_symbol', 'provider_symbol', 'security_id', 'event_date', 'event_type',
    ], dtype=str, keep_default_na=False)
    census = census.loc[census.security_id.isin(terms.v1_security_id)
                        & census.event_date.gt(str(close_dates[0].date()))
                        & census.event_date.le(str(close_dates[-1].date()))]
    assert census.event_type.eq('dividends').all()
    assert len(census) == len(terms) == 905
    assert set(terms.security_id) <= set(coverage.index)
    assert terms.v1_security_id.eq(terms.security_id.map(coverage.v1_security_id)).all()
    assert terms.ticker.eq(terms.security_id.map(coverage.ticker)).all()
    assert terms.provider_ticker.eq(terms.security_id.map(coverage.provider_ticker)).all()
    actual = set(zip(terms.ticker, terms.provider_ticker, terms.v1_security_id, terms.ex_date, strict=True))
    expected = set(zip(census.source_symbol, census.provider_symbol, census.security_id,
                       census.event_date, strict=True))
    assert actual == expected, 'Cash evidence must cover the exact source event census'
    assert not terms.duplicated(['security_id', 'ex_date']).any()
    grades = terms.donor_primary_archival.str.lower()
    assert grades.isin(['true', 'false', '1', '0']).all()
    admitted = grades.isin(['true', '1'])
    events, excluded = [], set(terms.ex_date.loc[~admitted])
    for row in terms.loc[admitted].itertuples(index=False):
        ex, pay = pd.Timestamp(row.ex_date), pd.Timestamp(row.pay_date)
        if pay > close_dates[-1]:
            assert row.contemporaneous_primary_pay_schedule.lower() in ('true', '1')
            assert row.declared_date and pd.Timestamp(row.declared_date) <= close_dates[-1]
        assert float(row.amount_usd) > 0 and pay > ex
        ex_index = close_dates.get_loc(ex)
        payable_index = exchange.searchsorted(pay)
        assert ex_index > 0 and payable_index < len(exchange)
        lag = payable_index - exchange.get_loc(ex)
        assert lag > 0 and lag == int(row.pay_lag_sessions)
        assert str(exchange[payable_index].date()) == row.pay_session
        evidence = row.source_url or row.source_path
        assert evidence
        events.append(market.CashEvent(ex_index, row.security_id, row.amount_usd, lag, evidence))
    return tuple(events), close_dates[1:].strftime('%Y-%m-%d').isin(excluded)


def load_source(plan, settings, rule):
    origin = pd.Timestamp(plan['origin'])
    exchange = pd.DatetimeIndex(pd.read_csv(audit.CALENDAR, usecols=['date']).date)
    assert exchange.is_unique and exchange.is_monotonic_increasing
    close_dates = exchange[exchange <= origin][-rule['historical_sessions']:]
    _, windows = gate.shared_inputs(settings, rule, origin.date() + timedelta(days=1))
    names, history = windows[origin.date()]
    coverage = pd.read_csv(COVERAGE).set_index('security_id', verify_integrity=True).loc[list(names)]
    assert len(names) == len(coverage) == plan['securities']
    assert history.shape == (len(close_dates), len(names))
    assert np.isfinite(history).all() and (history > 0).all()
    assert coverage.nominal_origin_close_matches_s04.all() and coverage.provider_basis_events.eq(0).all()
    prices = read_nominal_marks(names, close_dates, origin)
    events, unsupported = read_cash(coverage, close_dates, exchange)
    supplement_verification = SUPPLEMENT / 'verification.json'
    supplement_receipt = load_json(supplement_verification)
    cash_files = [SUPPLEMENT / name for name in ('cash_events.csv', 'donor_starts.csv')]
    for file in cash_files:
        assert file_info(file)['sha256'] == supplement_receipt['output_sha256'][file.name]
    s09 = load_json(gate.replay.PROTOCOL)
    files = [
        COVERAGE, audit.ANCHORS, audit.BARS, audit.EVENTS, audit.CALENDAR, gate.released.MANIFEST,
        gate.released.ADMISSIONS, gate.released.WINDOWS, gate.released.BARS, gate.replay.ENGINE.RELEASES,
        PROTOCOL, supplement_verification, *cash_files, annual.PROTOCOL, gate.PROTOCOL, gate.replay.PROTOCOL,
        *(ROOT / s09[key] for key in ('s04_protocol', 's06_protocol', 'path_protocol')),
    ]
    source = WideTape(origin.date(), names, tuple(close_dates.date), prices.iloc[-1].to_numpy(copy=True),
                      history, np.ascontiguousarray(prices.to_numpy()), events, tuple(map(file_info, files)),
                      {'first_close': str(close_dates[0].date()), 'close_count': len(close_dates),
                       'unresolved_return_sessions': int(unsupported.sum()), 'supported_events': len(events)},
                      unsupported)
    donors = pd.read_csv(SUPPLEMENT / 'donor_starts.csv', dtype=str)
    for width in plan['block_widths']:
        archived = donors.loc[(donors.width == str(width)) &
                              donors.archival_supported.str.lower().isin(['true', '1']), 'base_close']
        actual = [str(source.dates[index]) for index in source.block_starts(width)]
        assert archived.tolist() == actual, (width, archived.tolist(), actual)
    return source


def donor_summary(source, width, starts):
    disjoint = []
    for start in starts:
        if not disjoint or start >= disjoint[-1] + width:
            disjoint.append(int(start))
    return {
        'block_sessions': width, 'supported_starts': len(starts),
        'source_starts': [str(source.dates[index]) for index in starts],
        'maximum_nonoverlapping_return_blocks': len(disjoint),
        'disjoint_source_base_closes': [str(source.dates[index]) for index in disjoint],
    }


def play_wide(source, scenario, dates, protocol, args, solver_retries):
    design_for = gate.design_for
    allocation = gate.replay.allocation
    solve = allocation.solve_allocation
    minimize = allocation.minimize
    seed_offset = args[-1]['selection_seed']
    slots = annual.month_ends(dates[:len(scenario.prices)])
    signal_by_seed = {seed_offset + i: dates[slot] for i, slot in enumerate(slots)}

    def tighter_minimize(*fit_args, **kwargs):
        options = {**kwargs['options'], 'ftol': 1e-14, 'maxiter': 900}
        return minimize(*fit_args, **{**kwargs, 'options': options})

    with TemporaryDirectory(prefix='m05-wide-design-') as workspace:
        def disk_design(window, rule, config, seed):
            def solve_with_certificate(method, *solve_args, **kwargs):
                result = solve(method, *solve_args, **kwargs)
                if (result.success or result.status != 'solver_failed'
                        or result.optimality_gap is None
                        or result.optimality_gap <= allocation.OPTIMALITY_TOLERANCE):
                    return result
                with patch.object(allocation, 'minimize', tighter_minimize):
                    retried = solve(method, *solve_args, **kwargs)
                solver_retries.append({
                    'method': method, 'signal_date': str(signal_by_seed[seed]), 'design_seed': seed,
                    'original_gap': result.optimality_gap, 'retried_gap': retried.optimality_gap,
                    'certificate_tolerance': allocation.OPTIMALITY_TOLERANCE,
                    'retried_success': retried.success,
                })
                return retried

            with patch.object(allocation, 'solve_allocation', solve_with_certificate):
                names, history, law, cov, targets, factors, digest = design_for(window, rule, config, seed)
            file = Path(workspace) / f'{seed}.npy'
            np.save(file, factors, allow_pickle=False)
            return names, history, law, cov, targets, np.load(file, mmap_mode='r', allow_pickle=False), digest

        with patch.object(gate, 'design_for', disk_design):
            return annual.play_path(source, scenario, dates, protocol, *args)


def run(*, coverage_only=False, checkpoints=None):
    plan = load_json(PROTOCOL)
    protocol = load_json(annual.PROTOCOL)
    args = annual.execution_settings(protocol)
    settings, config, rule, _ = args
    source = load_source(plan, settings, rule)
    horizon = plan['horizon_sessions']
    assert horizon == protocol['horizon']
    extension = max(event.pay_lag for event in source.events)
    dates = annual.exchange_dates(source.origin, horizon, max(extension, protocol['settlement_sessions']))
    identity = tuple(map(file_info, (
        Path(__file__), Path(annual.__file__), Path(gate.__file__), Path(market.__file__),
        Path(annual.development.__file__), Path(gate.replay.__file__), Path(gate.replay.ENGINE.__file__),
        Path(gate.replay.s06_paths.__file__), Path(annual.risk.__file__),
        Path(gate.replay.allocation.__file__),
    )))
    experiment = sha256(json.dumps([source.receipts, identity], sort_keys=True).encode()).hexdigest()
    if checkpoints is not None:
        checkpoints.mkdir(parents=True, exist_ok=True)
    samples = []
    for width in plan['block_widths']:
        starts = source.block_starts(width)
        report = donor_summary(source, width, starts)
        if len(starts) and not coverage_only:
            rng = np.random.default_rng(plan['seed'] + width)
            samples_for_width = []
            draw_indices = rng.choice(starts, size=(plan['outer_draws_per_width'], horizon // width))
            for number, indices in enumerate(draw_indices, 1):
                path = None if checkpoints is None else checkpoints / f'{experiment}-{width}-{number}.json'
                if path is not None and path.is_file():
                    record = load_json(path)
                    assert record['starts'] == list(map(int, indices))
                    assert 'solver_retries' in record
                else:
                    scenario = annual.draw_scenario(source, indices, width, dates)
                    retries = []
                    cases = play_wide(source, scenario, dates, protocol, args, retries)
                    record = {'starts': list(scenario.starts), 'profiles': cases, 'solver_retries': retries}
                    if path is not None:
                        partial = path.with_suffix('.tmp')
                        partial.write_text(json.dumps(record, allow_nan=False))
                        partial.replace(path)
                samples_for_width.append(record)
                print(width, number, flush=True)
            report.update(paths=samples_for_width,
                          distinct_block_sequences=len({tuple(path['starts']) for path in samples_for_width}),
                          stats=annual.report_sample(samples_for_width, protocol, config,
                                                     float(settings['initial_capital_usd'])))
        samples.append(report)
    return {
        'id': plan['id'], 'coverage': source.coverage, 'samples': samples,
        'names': source.names, 'archive_qualified_broad_policy_var': False,
        'price_level_sha256': sha256(source.prices.tobytes()).hexdigest(),
        'history_sha256': sha256(source.history.tobytes()).hexdigest(),
        'receipts': source.receipts, 'code': identity, 'experiment': experiment,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--coverage-only', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--checkpoints', type=Path)
    args = parser.parse_args()
    result = run(coverage_only=args.coverage_only, checkpoints=args.checkpoints)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
