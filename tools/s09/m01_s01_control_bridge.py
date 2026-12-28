"""Check the dated 24-month S01 control and solve its common one-month target laws."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s07 import allocation
from tools.s09 import m03_long_common as development
from tools.s09 import m03_long_entry_probe as entry
from tools.s09 import m04_forecast_pair as forecast
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m01_s01_control_bridge'
PROTOCOL = OUT / 'protocol.json'
LABELS = ROOT / 'research/stages/s03/feature_release/development_labels.parquet'
ARCHIVE = development.OUT / 'holding_edition_summary.json'
RESEARCH_QUESTION = ROOT / 'research/stage_close/s01/README.md'


def known_labels(protocol, calendar):
    last = pd.Timestamp(protocol['last_signal'])
    labels = pd.read_parquet(LABELS, filters=[('signal_date', '<=', last)])
    labels['available_at_utc'] = pd.to_datetime(labels.available_at_utc, utc=True, format='mixed')
    assert not labels.duplicated(['signal_date', 'security_id']).any()
    observed = labels.loc[labels.status.eq('observed_saved_snapshot_proxy')].copy()
    available = observed.label_end_date.map(calendar.daily_bar_available_at_utc)
    assert observed.available_at_utc.ge(available).all()
    assert observed.label_end_date.gt(observed.signal_date).all()
    assert np.isfinite(observed.provider_adjusted_return_proxy).all()
    return observed


def mature_months(calendar, day, decision, count):
    month_ends = calendar.index[calendar.is_month_end & (calendar.index <= day)]
    ends = month_ends[calendar.loc[month_ends, 'daily_bar_available_at_utc'].lt(decision)]
    assert len(ends) > count
    ends = ends[-count:]
    starts = month_ends[month_ends.get_loc(ends[0]) - 1:month_ends.get_loc(ends[-1])]
    assert len(starts) == count and all(start < end for start, end in zip(starts, ends, strict=True))
    assert all(end.to_period('M') - start.to_period('M') == pd.offsets.MonthEnd(1)
               for start, end in zip(starts, ends, strict=True))
    return starts, ends


def historical_matrix(labels, starts, ends, names, decision):
    endpoint_by_start = pd.Series(ends, index=starts)
    known = labels.loc[labels.signal_date.isin(starts) & labels.security_id.isin(names)
                       & labels.available_at_utc.lt(decision)]
    assert known.label_end_date.eq(known.signal_date.map(endpoint_by_start)).all()
    shape = known.pivot(index='signal_date', columns='security_id', values='provider_adjusted_return_proxy')
    return shape.reindex(index=starts, columns=names)


def scenario_law(raw, means):
    adjusted = (raw - raw.mean(axis=0)) + means
    if not np.isfinite(adjusted).all() or (adjusted < -1).any():
        raise ValueError('Centered scenario law has an invalid single-share return')
    np.testing.assert_allclose(adjusted.mean(axis=0), means, atol=1e-14, rtol=0)
    np.testing.assert_allclose(np.cov(adjusted, rowvar=False, ddof=0), np.cov(raw, rowvar=False, ddof=0),
                               atol=1e-14, rtol=0)
    return adjusted


def solve_grid(law, cfg, protocol, names):
    probability = np.full(len(law), 1 / len(law))
    fee = float(Decimal(protocol['commission_bps_per_side']) / 10000)
    choices = [('markowitz', value) for value in protocol['markowitz_gamma']] + [('kelly', cfg['markowitz_gamma'])]
    solutions = []
    for method, gamma in choices:
        state = allocation.solve_allocation(
            method, law, probability, gamma=gamma, fee_rate=fee,
            max_weight=cfg['max_name_fraction'], max_risky_weight=cfg['max_equity_fraction'],
        )
        row = {'method': method, 'gamma': gamma if method == 'markowitz' else None,
               'success': state.success, 'status': state.status, 'certificate_gap': state.optimality_gap}
        if state.success:
            gross = allocation.portfolio_gross(law, state.weights, fee_rate=fee)
            score = allocation.portfolio_objective(method, gross, probability, gamma=gamma)
            np.testing.assert_allclose(score, state.objective, atol=1e-13, rtol=0)
            assert state.optimality_gap <= allocation.OPTIMALITY_TOLERANCE
            row.update({'objective': score, 'equity_fraction': float(state.weights.sum()),
                        'fee_fraction': state.fee_fraction, 'minimum_gross_multiplier': state.min_gross,
                        'positions': [[key, float(value)] for key, value in zip(names, state.weights, strict=True) if value > 1e-9]})
        else:
            row['message'] = state.message
        solutions.append(row)
    return solutions


def run():
    protocol = load_json(PROTOCOL)
    _, tape = entry.stage_inputs()
    start, stop = map(date.fromisoformat, (protocol['first_signal'], protocol['last_signal']))
    assert (min(tape[2]), max(tape[2])) == (start, stop)
    rules = load_json(gate.replay.PROTOCOL)
    s06 = ROOT / rules['s06_protocol']
    model = ROOT / rules['path_protocol']
    config, rule = load_json(model), load_json(s06)
    calendar = forecast.calendar_inputs()
    labels = known_labels(protocol, calendar)
    released = load_json(ARCHIVE)['coverage']
    wins = development.scenario_windows(tape[2], rule, start, entry.END)
    receipts, coverage, forecasts = [], [], []
    with threadpool_limits(limits=1):
        for signal, (names, history) in wins.items():
            day = pd.Timestamp(signal)
            decision = calendar.at[day, 'signal_at_utc']
            actual = pd.to_datetime(tape[2][signal].signal_at_utc, utc=True).unique()
            assert len(actual) == 1 and actual[0] == decision
            starts, ends = mature_months(calendar, day, decision, protocol['completed_cohorts'])
            matrix = historical_matrix(labels, starts, ends, names, decision)
            assert len(names) == released[str(signal)]['candidates_price_only']
            support = matrix.notna().sum()
            common = support.eq(protocol['completed_cohorts'])
            eligible = tuple(support.index[common])
            assert eligible
            values = matrix.loc[:, list(eligible)].to_numpy()
            means = values.mean(axis=0)
            shrink = protocol['mean_shrinkage']
            means_shrunk = (1 - shrink) * means + shrink * means.mean()
            by_width = {'signal_date': str(signal), 'decision_at_utc': decision.isoformat(),
                        'first_label_start': str(starts[0].date()), 'last_label_end': str(ends[-1].date()),
                        'base_width': len(names), 'complete_24m_width': len(eligible),
                        'incomplete_names': len(names) - len(eligible),
                        'minimum_observed_months_per_base_name': int(support.min())}
            coverage.append(by_width)
            shrunk = dict(zip(eligible, means_shrunk, strict=True))
            for key, count in support.items():
                forecasts.append({
                    'signal_date': str(signal), 'security_id': key, 'mature_labels': int(count),
                    'forecast': shrunk.get(key),
                })
            native = gate.replay.blocks(history[:, common.to_numpy()], rule, recent=False)
            month_law, block_law = scenario_law(values, means_shrunk), scenario_law(native, means_shrunk)
            solved = {'calendar_month': solve_grid(month_law, config, protocol, eligible),
                      's06_21_sessions': solve_grid(block_law, config, protocol, eligible)}
            if signal in (start, stop):
                other = labels.copy()
                future = other.available_at_utc.ge(decision)
                assert future.any()
                other.loc[future, 'provider_adjusted_return_proxy'] *= 3
                pd.testing.assert_frame_equal(historical_matrix(other, starts, ends, names, decision), matrix)
            receipts.append({'signal_date': str(signal), 'calendar_month_scenes': len(month_law),
                             's06_21_session_scenes': len(block_law), 'solved': solved})
            print(signal, len(names), len(eligible), sum(q['success'] for group in solved.values() for q in group),
                  flush=True)
    data = pd.DataFrame(forecasts).to_csv(index=False, lineterminator='\n', float_format='%.17g').encode()
    summary = {
        'id': protocol['id'], 'reserved_outcomes_read': False, 'held_portfolio_performance_computed': False,
        'gamma_selected': None, 'scope': protocol['scope'], 'dates': coverage, 'target_snapshots': receipts,
        'm03_base_width_range': [min(x['base_width'] for x in coverage), max(x['base_width'] for x in coverage)],
        'complete_24m_width_range': [min(x['complete_24m_width'] for x in coverage),
                                      max(x['complete_24m_width'] for x in coverage)],
        'dates_at_or_above_200': sum(x['complete_24m_width'] >= protocol['price_width_reference'] for x in coverage),
        'future_label_mutation_verified_at': [str(start), str(stop)],
        'forecast_csv_sha256': sha256(data).hexdigest(),
        'inputs': list(map(file_info, (PROTOCOL, LABELS, ARCHIVE, RESEARCH_QUESTION, s06, model,
                                       forecast.CALENDAR, gate.released.MANIFEST))),
        'code': list(map(file_info, (Path(__file__), Path(development.__file__), Path(allocation.__file__)))),
    }
    return summary, data


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    report, forecast_csv = run()
    if args.check:
        assert load_json(OUT / 'summary.json') == report
        assert (OUT / 'forecast_coverage.csv').read_bytes() == forecast_csv
    else:
        save_json(OUT / 'summary.json', report)
        (OUT / 'forecast_coverage.csv').write_bytes(forecast_csv)
    print(len(report['dates']), report['complete_24m_width_range'], report['dates_at_or_above_200'])


if __name__ == '__main__':
    main()
