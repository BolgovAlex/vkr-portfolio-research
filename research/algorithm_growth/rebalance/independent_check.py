"""Independently check the H22 report against raw proxy cash flows and past-only choices."""

import csv
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
from pathlib import Path

import pyarrow.parquet as pq


ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
FEE = D('0.0003')


def read_csv(path):
    with (ROOT / path).open() as stream:
        return list(csv.DictReader(stream))


def assert_close(left, right, tol=D('5e-11')):
    assert abs(left - right) <= tol, (left, right)


def main():
    report = json.loads((OUT / 'result.json').read_text(), parse_float=D)
    for path, digest in report['input_sha256'].items():
        assert sha256((ROOT / path).read_bytes()).hexdigest() == digest
    choices, proposals = report['choices'], report['proposals']
    for year, rule in choices.items():
        past = [x for x in proposals if x['year'] < int(year) and not x['quarantined_names']]
        assert len(past) == rule['past_proposals']
        distances = []
        for band, reported_gap in rule['calibration_gaps'].items():
            threshold = D(band)
            got = sum(x['signal_turnover'] for x in past if x['signal_turnover'] > threshold)
            want = sum(x['signal_turnover'] for x in past if x['error_gate'])
            actual_gap = abs(got - want)
            assert_close(actual_gap, reported_gap)
            distances.append((actual_gap, threshold))
        assert rule['band'] == (min(distances)[1] if len(past) >= 6 else None)

    trades = [x for x in read_csv('research/studies/rebalance_uncertainty/trades.csv')
              if x['arm'] == 'fee' and x['period'] != 'full']
    signal_keys = {x['signal'] for x in proposals if x['reason'] == 'observed'}
    price_keys = {x[day] for x in proposals if x['reason'] == 'observed' for day in ('fill', 'terminal')}
    tickers = {x['provider_ticker'] for x in trades if x['signal_day'] in signal_keys}
    prices = pq.read_table(ROOT / 'research/data_foundation/s02_daily/development_warmup_closes.parquet',
                          columns=['session_date', 'provider_ticker', 'adjusted_close_archive'],
                          filters=[('provider_ticker', 'in', sorted(tickers - {'IEF'}))])
    marks = {(x['session_date'].date().isoformat(), x['provider_ticker']): D(str(x['adjusted_close_archive']))
             for x in prices.to_pylist() if x['session_date'].date().isoformat() in price_keys}
    for row in read_csv('research/studies/drawdown_control/inputs/defensive_funds.csv'):
        if row['ticker'] == 'IEF' and row['date'] in price_keys:
            marks[row['date'], 'IEF'] = D(row['nav_total_return_index'])

    ledger = {(x['period'], x['day']): D(x['nav']) for x in read_csv('research/studies/rebalance_uncertainty/daily.csv')
              if x['arm'] == 'fee' and x['period'] != 'full'}
    rates = [(x['date'], D(x['rf_fraction'])) for x in read_csv('data/long_history/market/sessions.csv')
             if min(price_keys) <= x['date'] <= max(price_keys)]
    scored = []
    with localcontext() as context:
        context.prec = 45
        for row in proposals:
            if row['reason'] != 'observed':
                assert 'net_incremental_nav' not in row
                continue
            initial, final = row['fill'], row['terminal']
            end_cash = D(1)
            for date, rate in rates:
                if initial < date <= final:
                    end_cash *= 1 + rate
            assert_close(end_cash, row['cash_gross'])
            weights = [x for x in trades if x['period'] == str(row['year']) and x['signal_day'] == row['signal']]
            assert weights
            fees, signed_gain, turnover = D(0), D(0), D(0)
            for trade in weights:
                ticker = trade['provider_ticker']
                principal = D(trade['executed_units']) * D(trade['proxy_close'])
                fee = abs(principal) * FEE
                assert_close(fee, D(trade['fee_usd']))
                signed_gain += principal * (marks[final, ticker] / marks[initial, ticker] - end_cash)
                fees += fee
                turnover += abs(principal)
            opening = ledger[str(row['year']), initial] + fees
            net = (signed_gain - fees * end_cash) / opening
            actual_turnover = turnover / opening
            assert_close(net, row['net_incremental_nav'])
            assert_close(actual_turnover, row['actual_turnover'])
            if row['band_gate'] is not None:
                assert row['band_gate'] == (row['signal_turnover'] > row['band'])
                scored.append((row['error_gate'], row['band_gate'], net, actual_turnover))

        aggregate = report['common_observed']
        assert len(scored) == aggregate['opportunities']
        assert sum(left != right for left, right, _, _ in scored) == aggregate['disagreement']
        for index, name in enumerate(('error', 'band')):
            assert_close(sum(row[2] for row in scored if row[index]), aggregate[f'sum_net_increment_{name}'])
            assert_close(sum(row[3] for row in scored if row[index]), aggregate[f'actual_turnover_{name}'])
    print(f'Independent check: {len(proposals)} proposals, {len(choices)} year decisions, {len(scored)} paired payoffs')


if __name__ == '__main__':
    main()
