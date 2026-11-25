"""Verify live H43 dispatch and risk math against all archived H43 decisions."""

from argparse import ArgumentParser
from decimal import Decimal
from hashlib import file_digest
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from route import RiskRouter


HERE = Path(__file__).resolve().parent


def sha(path):
    with path.open('rb') as source:
        return file_digest(source, 'sha256').hexdigest()


def verify_values(actual, expected):
    assert actual['passes'] == expected['passes']
    return max(abs(actual[k] - expected[k]) for k in ('es', 'var', 'upper_var_95'))


def run(args):
    router = RiskRouter(h43=args.h43 / 'run.py', h38=args.h38, h32=args.h32)
    source = args.h43 / 'result.json'
    prior = json.loads(source.read_text())
    previous = {(row['signal'], row['method']): row for row in prior['packets']}
    old, books, signals, eligible, sessions, prices = router.h32.read_data(args.root, args.inputs)
    wide = prices.pivot(index='date', columns='ticker', values='adj_close')
    vendors = prices.pivot(index='date', columns='ticker', values='source')
    output = {'protocol_sha256': sha(HERE / 'protocol.json'), 'router_sha256': sha(HERE / 'route.py'),
              'h43_result_sha256': sha(source), 'checked_design_grid_cells': 0, 'checked_modes': 0,
              'scored_packets': 0, 'unsupported_packets': 0, 'maximum_risk_coefficient_delta': 0., 'unsupported': []}
    for signal, receipts in zip(signals, prior['seed_records'], strict=True):
        assert signal == receipts['signal']
        day = pd.Timestamp(signal)
        past = sessions[sessions <= day][-253:]
        roster = eligible.loc[eligible.signal_date.eq(day) & eligible.first_session.le(past[0])].sort_values('security_id')
        keys = roster.provider_ticker
        bars = wide.reindex(index=past, columns=keys)
        keep = bars.notna().all() & vendors.reindex(index=past, columns=keys).nunique().eq(1)
        roster = roster[roster.provider_ticker.isin(bars.columns[keep])]
        assert len(roster) == old['roster_by_signal'][signal]
        nominal = dict(zip(roster.security_id, roster.close_nominal_candidate_usd, strict=True))
        law = router.paths(names=roster.security_id, history=bars.loc[:, roster.provider_ticker].to_numpy(),
                           design_seed=receipts['design_seed'], validation_seed=receipts['validation_seed'])
        assert (law.design_receipt, law.validation_receipt) == (
            receipts['design_indices_sha256'], receipts['validation_indices_sha256'])
        for method, book in ((method, books[method]) for method in router.h32.METHODS):
            packet = dict(book['orders_common'])[signal]
            decision = book['decisions'][signal]
            archived = previous[(signal, method)]
            for mode in ('original', 'static_75', 'h43'):
                selected, audit = router.select(
                    signal=signal, method=method, mode=mode, held=decision['signal_positions'],
                    prices=nominal, nav=decision['signal_nav_usd'], cash=decision['settled_cash_on_signal_usd'],
                    fee='0.0003', orders=packet, law=law,
                )
                output['checked_modes'] += 1
                if archived['status'] == 'unsupported':
                    assert audit['status'] == 'unsupported_history'
                    assert audit['missing_issues'] == archived['missing_issue_keys']
                    if mode == 'h43':
                        assert all(q < 0 for _, q, _ in selected)
                        output['unsupported_packets'] += 1
                        output['unsupported'].append(audit)
                    continue
                report = archived['design']
                assert audit['chosen_design_ratio'] == report['selected_ratio']
                control = report['grid'][audit['submitted_ratio']]
                assert dict((k, int(q)) for k, q, _ in selected) == control['orders_whole_lots']
                assert Decimal(audit['submitted_buy_reservation_usd']) == Decimal(control['buy_reservation_at_limits_usd'])
                if mode == 'h43':
                    output['scored_packets'] += 1
                    for ratio in report['grid']:
                        diff = verify_values(audit['design_grid'][ratio], report['grid'][ratio]['stats'])
                        output['maximum_risk_coefficient_delta'] = max(output['maximum_risk_coefficient_delta'], diff)
                        output['checked_design_grid_cells'] += 1
                label = {'original': 'original', 'static_75': 'static_75', 'h43': 'fixed_selected'}[mode]
                if label == 'fixed_selected' and audit['chosen_design_ratio'] is None:
                    label = 'cancel_buys_keep_sells'
                diff = verify_values(audit['chosen_dispatch_validation'], archived['validation'][label])
                output['maximum_risk_coefficient_delta'] = max(output['maximum_risk_coefficient_delta'], diff)
    assert output['checked_design_grid_cells'] == 115
    assert output['maximum_risk_coefficient_delta'] <= 2e-12
    return output


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--inputs', type=Path, required=True)
    p.add_argument('--h43', type=Path, required=True)
    p.add_argument('--h38', type=Path, required=True)
    p.add_argument('--h32', type=Path, required=True)
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    with threadpool_limits(limits=1):
        measurement = run(args)
    output = HERE / 'archived_parity.json'
    content = json.dumps(measurement, ensure_ascii=False, indent=2) + '\n'
    if args.check:
        assert output.read_text() == content
    else:
        output.write_text(content)
    print(f"Archived dispatch parity, {measurement['scored_packets']} scored and "
          f"{measurement['unsupported_packets']} unsupported packets, "
          f"max risk discrepancy {measurement['maximum_risk_coefficient_delta']:.3g}")


if __name__ == '__main__':
    main()
