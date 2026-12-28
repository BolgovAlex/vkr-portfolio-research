"""Diagnose H22 decisions and one-step net payoffs from archived common proposals."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
S07 = 'research/studies/rebalance_uncertainty'
OUT = 'research/algorithm_growth/rebalance'
BARS = 'research/data_foundation/s02_daily/development_warmup_closes.parquet'
LABELS = 'research/stages/s03/feature_release/development_labels.parquet'
SESSIONS = 'data/long_history/market/sessions.csv'
FUNDS = 'research/studies/drawdown_control/inputs/defensive_funds.csv'
GRID = (0., .4, .8, 1.2, 1.6)
FEE = .0003
LAST = pd.Timestamp('2021-12-31')
FUND = 'FUND.IEF'


class Inputs:
    def __init__(self):
        self.sha256 = {}

    def read(self, name):
        path = ROOT / name
        self.sha256[name] = sha256(path.read_bytes()).hexdigest()
        return path

    def checked_s07(self, name, report):
        path = self.read(f'{S07}/{name}')
        assert self.sha256[f'{S07}/{name}'] == report['output_sha256'][name]
        return path


def quarantine(inputs):
    def keys(name):
        frame = pd.read_csv(inputs.read(name), parse_dates=['signal_date'])
        return set(zip(frame.signal_date, frame.security_id, strict=True))
    directories = ['research/stages/s02/identity_round2', 'research/stages/s02/identity_round3']
    admission = set.union(*(keys(f'{x}/admission_quarantine_keys.csv') for x in directories))
    labels = set.union(*(keys(f'{x}/label_quarantine_keys.csv') for x in directories))
    mdt = keys('research/stages/s02/mdt_identity/quarantine_keys.csv')
    return admission | mdt, labels


def draft_opportunities(inputs, archive_report, bad_signals):
    decisions = pd.read_csv(inputs.checked_s07('decisions.csv', archive_report), parse_dates=['day'])
    orders = pd.read_csv(inputs.checked_s07('orders.csv', archive_report), parse_dates=['signal_day'])
    trades = pd.read_csv(inputs.checked_s07('trades.csv', archive_report), parse_dates=['signal_day', 'day'])
    ledger = pd.read_csv(inputs.checked_s07('daily.csv', archive_report), parse_dates=['day'])
    chosen = decisions.loc[decisions.period.ne('full') & decisions.arm.eq('fee') &
                           decisions.action.eq('accept') & ~decisions.mandatory_exit & ~decisions.risk_restore]
    orders = orders.loc[orders.period.ne('full') & orders.arm.eq('fee')]
    assert not orders.duplicated(['period', 'signal_day', 'security_id']).any()
    by_signal = {x: group.set_index('security_id') for x, group in orders.groupby(['period', 'signal_day'])}
    out = []
    for item in chosen.sort_values('day').itertuples():
        order = by_signal[item.period, item.day]
        assert len(order) == item.optional_names == item.order_count and item.day.year == int(item.period)
        assert item.expected_gain > item.estimated_fee and item.estimated_fee > 0
        accept = item.expected_gain > item.estimated_fee + item.forecast_error
        assert accept == item.accepts_with_error
        blocked = sorted(name for name in order.index if (item.day, name) in bad_signals)
        out.append(({
            'year': int(item.period), 'signal': item.day, 'signal_turnover': item.estimated_fee / FEE,
            'expected_gain': item.expected_gain, 'estimated_fee': item.estimated_fee,
            'forecast_error': item.forecast_error, 'error_gate': bool(accept), 'quarantined_names': blocked,
        }, order))
    return out, trades, ledger


def selection(proposals):
    rows, cuts = [], {}
    for original, _ in proposals:
        if original['quarantined_names']:
            continue
        year = original['year']
        if year not in cuts:
            past = [x for x in rows if x['year'] < year]
            target = sum(x['signal_turnover'] for x in past if x['error_gate'])
            losses = {value: abs(sum(x['signal_turnover'] for x in past if x['signal_turnover'] > value) - target)
                      for value in GRID}
            chosen = min(GRID, key=lambda x: (losses[x], x)) if len(past) >= 6 else None
            cuts[year] = {'past_proposals': len(past), 'past_signal_turnover_candidate': target,
                          'calibration_gaps': {str(k): v for k, v in losses.items()}, 'band': chosen}
        rows.append(original)
    return cuts


def evaluate(proposal, order, sessions, quotes, funds, observed, bad_labels, trades, ledger):
    signal, year = proposal['signal'], str(proposal['year'])
    if proposal['quarantined_names']:
        return {'reason': 'signal_quarantine'}
    fill = sessions.index[sessions.index.get_loc(signal) + 1]
    month = signal.to_period('M') + 1
    terminal = sessions.index[sessions.index.to_period('M') == month][-1]
    assert signal < fill <= terminal <= LAST
    payment = trades.loc[trades.period.eq(year) & trades.arm.eq('fee') & trades.signal_day.eq(signal)]
    payment = payment.set_index('security_id', verify_integrity=True)
    if payment.empty:
        return {'reason': 'no_fill_after_archived_signal', 'fill': fill, 'terminal': terminal}
    assert set(payment.index) == set(order.index) and payment.day.eq(fill).all()
    assert payment.provider_ticker.equals(order.loc[payment.index].provider_ticker)
    np.testing.assert_allclose(payment.submitted_units, order.loc[payment.index].submitted_units, rtol=1e-10)
    keys = [signal, fill, terminal]
    cash_gross = float(np.prod(1 + sessions.loc[fill:terminal, 'rf_fraction'].iloc[1:]))
    gains, missing = {}, {}
    for name, trade in payment.iterrows():
        ticker = trade.provider_ticker
        if name == FUND:
            series = funds.reindex(keys)
        else:
            if (signal, name) in bad_labels or observed.get((signal, name)) != terminal:
                missing[name] = 'no_same_issue_observed_label'
                continue
            if ticker not in quotes:
                missing[name] = 'no_archive_prices'
                continue
            status = quotes[ticker].reindex(keys)
            if status['source'].isna().any() or not status['source'].nunique() == 1:
                missing[name] = 'missing_or_inconsistent_quote_source'
                continue
            series = status.adjusted_close_archive
        if not np.isfinite(series).all() or not (series > 0).all():
            missing[name] = 'invalid_archived_price'
            continue
        if not np.isclose(series.loc[fill] / series.loc[signal],
                          trade.proxy_close / order.at[name, 'signal_close'], rtol=1e-8, atol=0):
            missing[name] = 'signal_to_fill_proxy_ratio_mismatch'
            continue
        gross = float(series.loc[terminal] / series.loc[fill])
        gains[name] = float(trade.executed_units * trade.proxy_close * (gross - cash_gross))

    details = {'fill': fill, 'terminal': terminal, 'missing_names': missing, 'cash_gross': cash_gross}
    actual_notional = payment.executed_units * payment.proxy_close
    fee = float(payment.fee_usd.sum())
    np.testing.assert_allclose(fee, actual_notional.abs().sum() * FEE, atol=1e-7, rtol=1e-9)
    row, = ledger.loc[ledger.period.eq(year) & ledger.arm.eq('fee') & ledger.day.eq(fill)].nav
    pre_fee = float(row + fee)
    details.update({'actual_turnover': float(actual_notional.abs().sum() / pre_fee), 'carried_fee_usd': fee * cash_gross})
    if missing:
        return {**details, 'reason': 'incomplete_terminal_quote_or_basis'}
    assert len(gains) == len(order)
    payoff = sum(gains.values()) - fee * cash_gross
    return {**details, 'reason': 'observed', 'net_incremental_usd': payoff, 'net_incremental_nav': payoff / pre_fee}


def outcome_stats(rows, *, observed_only):
    support = [x for x in rows if x['band_gate'] is not None and
               (x['reason'] == 'observed' if observed_only else 'actual_turnover' in x)]
    def aggregate(rule, field):
        return sum(x[field] for x in support if x[rule])
    error, band = (aggregate(rule, 'actual_turnover') for rule in ('error_gate', 'band_gate'))
    gap = abs(error - band)
    data = {'opportunities': len(support), 'accept_error': sum(x['error_gate'] for x in support),
            'accept_band': sum(x['band_gate'] for x in support),
            'disagreement': sum(x['error_gate'] != x['band_gate'] for x in support),
            'actual_turnover_error': error, 'actual_turnover_band': band,
            'relative_turnover_gap': gap / error if error else None,
            'same_turnover_within_10pct': gap <= .1 * error if support else None}
    if observed_only:
        results = [aggregate(rule, 'net_incremental_nav') for rule in ('error_gate', 'band_gate')]
        data.update({'sum_net_increment_error': results[0], 'sum_net_increment_band': results[1],
                     'sum_net_increment_error_minus_band': results[0] - results[1]})
    return data


def main(check=False):
    inputs = Inputs()
    plan = json.loads(inputs.read(f'{OUT}/one_step_protocol.json').read_text())
    assert not plan['reserved_outcomes_read']
    prior = json.loads(inputs.read(f'{S07}/result.json').read_text())
    inputs.read(f'{OUT}/blocked_exact_replay.json')
    cfg = json.loads(inputs.read(f'{S07}/protocol.json').read_text())
    assert cfg['fee_bps_per_side'] / 10000 == FEE
    bad_signals, bad_labels = quarantine(inputs)
    proposals, trades, ledger = draft_opportunities(inputs, prior, bad_signals)
    choices = selection(proposals)
    # Calibration is finalized before any source of the mark at the end is opened.
    sessions = pd.read_csv(inputs.read(SESSIONS), parse_dates=['date'], index_col='date').loc[:LAST]
    raw = pd.read_parquet(inputs.read(BARS), columns=['session_date', 'provider_ticker', 'adjusted_close_archive', 'source'],
                          filters=[('session_date', '>=', proposals[0][0]['signal']), ('session_date', '<=', LAST)])
    quote_names = set().union(*(set(order.provider_ticker) for _, order in proposals)) - {'IEF'}
    quotes = {name: group.set_index('session_date', verify_integrity=True)
              for name, group in raw.loc[raw.provider_ticker.isin(quote_names)].groupby('provider_ticker')}
    labels = pd.read_parquet(inputs.read(LABELS), filters=[('signal_date', '<=', LAST)])
    assert not labels.duplicated(['signal_date', 'security_id']).any()
    observed = labels.loc[labels.status.eq('observed_saved_snapshot_proxy')].set_index(
        ['signal_date', 'security_id']).label_end_date.to_dict()
    funds = pd.read_csv(inputs.read(FUNDS), parse_dates=['date']).query("ticker == 'IEF'").set_index('date')
    rows = []
    for proposal, order in proposals:
        result = evaluate(proposal, order, sessions, quotes, funds.nav_total_return_index, observed, bad_labels,
                          trades, ledger)
        band = choices.get(proposal['year'], {}).get('band')
        control = None if band is None or proposal['quarantined_names'] else bool(proposal['signal_turnover'] > band)
        rows.append({**proposal, 'band': band, 'band_gate': control, **result})

    diagnostics = {'experiment': plan['id'], 'choices': choices, 'proposals': rows,
                   'all_released_fills': outcome_stats(rows, observed_only=False),
                   'common_observed': outcome_stats(rows, observed_only=True),
                   'by_year': {year: outcome_stats([x for x in rows if x['year'] == year], observed_only=True)
                               for year in sorted(choices)},
                   'reserved_outcomes_read': False, 'input_sha256': inputs.sha256,
                   'code_sha256': sha256(Path(__file__).read_bytes()).hexdigest()}
    result = (json.dumps(diagnostics, indent=2, allow_nan=False, default=lambda x: x.date().isoformat()) + '\n').encode()
    output = ROOT / OUT / 'result.json'
    if check:
        assert output.read_bytes() == result
    else:
        output.write_bytes(result)
    print('candidate signals', len(rows), 'observed baskets', sum(x['reason'] == 'observed' for x in rows))
    print(diagnostics['common_observed'])


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    main(parser.parse_args().check)
