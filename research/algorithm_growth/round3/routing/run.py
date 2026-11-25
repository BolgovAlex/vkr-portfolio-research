"""Select a whole-lot buy dispatch on one scenario set and certify on another."""

import argparse
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from itertools import product
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
PROTOCOL = HERE / 'protocol.json'


def load_module(path, name):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def digest(path):
    h = sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def log_law(history):
    assert history.shape[0] == 253 and np.isfinite(history).all() and (history > 0).all()
    gross = history[21:] / history[:-21]
    mean = np.full(len(gross), 1 / len(gross)) @ gross
    target = (mean + mean.mean()) / 2
    return np.log(gross * (target / mean))


def sample(log_blocks, rng_seed, count):
    indices = np.random.default_rng(rng_seed).integers(0, len(log_blocks), size=(count, 12))
    returns = np.concatenate([np.expm1(log_blocks[part].sum(axis=1)) for part in np.array_split(indices, 8)])
    return returns, sha256(indices.astype('<i8', copy=False).tobytes()).hexdigest()


def payoff_terms(packet, terminal_returns):
    held = -terminal_returns @ packet['base_weights']
    incremental = -terminal_returns[:, packet['ordered_columns']] * packet['payoff_weights']
    incremental += packet['transition_weights']
    return held, np.maximum(incremental, 0.)


def envelope(held, positive_terms, fraction):
    loss = held + positive_terms @ fraction
    assert np.max(loss) <= 1 + 2e-12
    return loss


def stat(ref, loss):
    return ref.stats(loss, *ref.PROFILES['conservative'])


def fixed_dispatches(packet, ratios, base):
    full = sum(packet['buy_reservations_decimal'])
    dispatches = {}
    for ratio in ratios:
        limit = full * D(ratio)
        fraction, used = base.uniform_dispatch(packet, min(packet['cash'], limit), D(ratio))
        placed = fraction * packet['quantities']
        assert np.max(np.abs(np.rint(placed) - placed)) <= 1e-10
        lots = np.rint(placed).astype(int)
        buys = [int(qty) for qty, cash in zip(lots, packet['buy_reservations_decimal'], strict=True) if cash]
        sells = [int(qty) for qty, cash in zip(lots, packet['buy_reservations_decimal'], strict=True) if not cash]
        was_sells = [int(qty) for qty, cash in zip(packet['quantities'], packet['buy_reservations_decimal'], strict=True) if not cash]
        assert sells == was_sells and D(0) <= used <= limit <= packet['cash']
        if ratio == '0.00':
            assert not any(buys)
        if ratio == '1.00':
            assert np.array_equal(fraction, np.ones(len(lots))) and used == full
        dispatches[ratio] = (fraction, {'buy_reservation_at_limits_usd': str(used), 'buy_shares': sum(buys),
                                       'buy_orders': sum(q > 0 for q in buys), 'sell_orders': len(sells),
                                       'buy_reservation_fraction': float(used / full) if full else None,
                                       'orders_whole_lots': {key: int(count) * (1 if cash else -1)
                                                            for key, count, cash in zip(packet['orders'], lots,
                                                                                       packet['buy_reservations_decimal'],
                                                                                       strict=True) if count}})
    return dispatches, full


def prepare_design(packet, returns, ratios, base, ref):
    dispatches, full = fixed_dispatches(packet, ratios, base)
    held, gains = payoff_terms(packet, returns)
    details = {ratio: {**receipt, 'stats': stat(ref, envelope(held, gains, fraction))}
               for ratio, (fraction, receipt) in dispatches.items()}
    accepted = [ratio for ratio in ratios if details[ratio]['stats']['passes']]
    selected = accepted[-1] if accepted else None
    return selected, dispatches, {
        'original_buy_reservation_usd': str(full), 'opening_settled_cash_usd': str(packet['cash']),
        'held_only': stat(ref, held), 'grid': details, 'selected_ratio': selected,
    }


def validation(packet, returns, dispatches, selected, ref):
    held, gains = payoff_terms(packet, returns)
    variants = {'original': '1.00', 'cancel_buys_keep_sells': '0.00', 'static_75': '0.75'}
    if selected is not None:
        variants['fixed_selected'] = selected
    losses = {key: envelope(held, gains, dispatches[ratio][0]) for key, ratio in variants.items()}
    for loss in losses.values():
        assert np.max(losses['cancel_buys_keep_sells'] - loss) <= 2e-13
        assert np.max(loss - losses['original']) <= 2e-13
    assert np.max(held - losses['cancel_buys_keep_sells']) <= 2e-13
    result = {name: stat(ref, loss) for name, loss in losses.items()}
    result['held_only'] = stat(ref, held)
    if not result['held_only']['passes']:
        blocking_layer = 'held_only'
    elif not result['cancel_buys_keep_sells']['passes']:
        blocking_layer = 'retained_sell_options'
    elif not result['original']['passes']:
        blocking_layer = 'original_buy_options'
    else:
        blocking_layer = None
    result['first_uncertified_layer'] = blocking_layer
    chosen = result.get('fixed_selected')
    result['positive_presized_validation_rescue'] = bool(
        chosen and chosen['passes'] and not result['original']['passes'] and dispatches[selected][1]['buy_shares'] > 0
    )
    result['static_75_validation_rescue'] = bool(
        result['static_75']['passes'] and not result['original']['passes'] and dispatches['0.75'][1]['buy_shares'] > 0
    )
    return result


def independent_fixture(ref):
    rng = np.random.default_rng(430003)
    maximum = 0.
    for qty in ((0, 2, 3), (1, 0, 2), (1, 3, 3), (2, 1, 1)):
        lots = np.array(qty)
        base = rng.uniform(-.04, .09, size=20)
        marginal = rng.uniform(-.03, .05, size=(20, len(qty)))
        alternatives = np.array(list(product(*(range(q + 1) for q in qty))))
        exact = (base[:, None] + marginal @ alternatives.T).max(axis=1)
        formula = envelope(base, np.maximum(marginal, 0), lots)
        maximum = max(maximum, float(np.max(np.abs(exact - formula))))
    assert maximum <= 4e-16
    # The 99% quantile leaves 20.48 equally weighted losses in the ES tail.
    tail = np.arange(2048) / 10000
    measured = stat(ref, tail)
    independent_es = (sum(tail[-20:]) + .48 * tail[-21]) / 20.48
    assert abs(measured['es'] - independent_es) < 2e-14
    return {'whole_share_fill_paths_checked': 80, 'max_exact_loss_error': maximum,
            'fractional_es_99_recomputed': independent_es}


def summarize(rows):
    scored = [row for row in rows if row['status'] == 'scored']
    return {
        'packets': len(rows), 'scored': len(scored), 'statuses': dict(Counter(row['status'] for row in rows)),
        'no_feasible_design': sum(row['design']['selected_ratio'] is None for row in scored),
        'chosen_design_size_counts': dict(Counter(str(row['design']['selected_ratio']) for row in scored)),
        'validation_certified_original': sum(row['validation']['original']['passes'] for row in scored),
        'validation_certified_cancel_buys_keep_sells': sum(row['validation']['cancel_buys_keep_sells']['passes'] for row in scored),
        'validation_certified_static_75': sum(row['validation']['static_75']['passes'] for row in scored),
        'validation_certified_selected': sum(row['validation'].get('fixed_selected', {}).get('passes', False) for row in scored),
        'selected_design_certifies_validation_does_not': [
            {'method': row['method'], 'signal': row['signal'], 'ratio': row['design']['selected_ratio']}
            for row in scored if row['design']['selected_ratio'] is not None and not row['validation']['fixed_selected']['passes']],
        'positive_presized_validation_rescues': [{'method': row['method'], 'signal': row['signal'],
                                                 'ratio': row['design']['selected_ratio']}
                                                for row in scored if row['validation']['positive_presized_validation_rescue']],
        'static_75_validation_rescues': [{'method': row['method'], 'signal': row['signal']}
                                        for row in scored if row['validation']['static_75_validation_rescue']],
        'validation_first_uncertified_layer': dict(Counter(str(row['validation']['first_uncertified_layer'])
                                                            for row in scored)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=WORK / 'archive_root')
    parser.add_argument('--inputs', type=Path, default=WORK / 'hyp_risk/inputs')
    parser.add_argument('--h38', type=Path, default=WORK / 'round3_risk/run.py')
    parser.add_argument('--h32', type=Path, default=WORK / 'round2/risk/risk_h32.py')
    parser.add_argument('--output', type=Path, default=HERE / 'result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()

    plan = json.loads(PROTOCOL.read_text())
    ratios = plan['grid']
    assert tuple(map(float, ratios)) == (0., .25, .5, .75, 1.)
    base, ref = load_module(args.h38, 'h38_dispatch'), load_module(args.h32, 'h32_scenario')
    spans, count = plan['randomization'], plan['randomization']['paths_per_split']
    assert count == 2048
    with threadpool_limits(limits=1):
        archive, methods, signals, eligible, sessions, prices = ref.read_data(args.root, args.inputs)
        wide = prices.pivot(index='date', columns='ticker', values='adj_close')
        vendors = prices.pivot(index='date', columns='ticker', values='source')
        rows, seed_records = [], []
        for i, signal in enumerate(signals):
            stamp = pd.Timestamp(signal)
            dates = sessions[sessions <= stamp][-253:]
            selected = eligible.loc[eligible.signal_date.eq(stamp) & eligible.first_session.le(dates[0])]
            selected = selected.sort_values('security_id')
            value = wide.reindex(index=dates, columns=selected.provider_ticker)
            full_coverage = value.notna().all() & vendors.reindex(index=dates, columns=value.columns).nunique().eq(1)
            selected = selected.loc[selected.provider_ticker.isin(value.columns[full_coverage])]
            assert len(selected) == archive['roster_by_signal'][signal]
            names = list(selected.security_id)
            quotes = dict(zip(names, selected.close_nominal_candidate_usd, strict=True))
            blocks = log_law(value.loc[:, selected.provider_ticker].to_numpy())
            design_seed = spans['design_seed_base'] + i * spans['signal_stride']
            validation_seed = spans['validation_seed_base'] + i * spans['signal_stride']
            simulated, design_hash = sample(blocks, design_seed, count)

            # Select both arm sizes before any draw from the common validation batch.
            locked = []
            for method in ref.METHODS:
                packet, status = base.wire_orders(methods[method], signal, names, quotes)
                row = {'signal': signal, 'method': method, 'status': status}
                if packet is None:
                    book = methods[method]
                    holdings = book['decisions'][signal]['signal_positions']
                    batch = dict(book['orders_common']).get(signal, [])
                    row['missing_issue_keys'] = sorted((holdings.keys() | {x[0] for x in batch}) - quotes.keys())
                    rows.append(row)
                    continue
                chosen, sizes, design_report = prepare_design(packet, simulated, ratios, base, ref)
                row['design'] = design_report
                rows.append(row)
                locked.append((packet, chosen, sizes, row))

            held_out, validation_hash = sample(blocks, validation_seed, count)
            assert design_hash != validation_hash
            seed_records.append({'signal': signal, 'design_seed': design_seed, 'validation_seed': validation_seed,
                                 'design_indices_sha256': design_hash, 'validation_indices_sha256': validation_hash})
            for packet, chosen, sizes, row in locked:
                row['validation'] = validation(packet, held_out, sizes, chosen, ref)

    assert len(rows) == 24
    assert len({row[key] for row in seed_records for key in ('design_seed', 'validation_seed')}) == 24
    resolved = {name: ref.resolve(args.root, args.inputs, name) for name in ref.SRC if name != 'h25'}
    report = {'study': 'H43', 'summary': summarize(rows), 'seed_records': seed_records,
              'verification': independent_fixture(ref), 'packets': rows,
              'provenance': {'protocol_sha256': digest(PROTOCOL), 'run_sha256': digest(Path(__file__)),
                             'h32_sha256': digest(args.h32), 'h38_sha256': digest(args.h38),
                             'input_sha256': {name: digest(path) for name, path in resolved.items()}}}
    payload = json.dumps(report, indent=2, allow_nan=False) + '\n'
    if args.check:
        assert args.output.read_text() == payload
    else:
        args.output.write_text(payload)
    print(json.dumps(report['summary'], indent=2))


if __name__ == '__main__':
    main()
