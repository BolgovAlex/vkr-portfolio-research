"""Уточнить условную точность для двух фиксированных мартовских пакетов P2."""

from argparse import ArgumentParser
from dataclasses import dataclass
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_transfer.run import paired_comparison
from tools.s08.risk import expected_shortfall
from tools.s09 import partial_fill_envelope as core


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '57a25409dae66528afcc6f1474e769aeea8c72f20d79bba8461f8acae3458c5f'
REFERENCE = 'uniform'
CANDIDATE = 'sample_covariance_with_growth_floor'
PACKAGES = (REFERENCE, CANDIDATE)


@dataclass(frozen=True)
class Portfolio:
    exposure: np.ndarray
    transition: np.ndarray
    transition_total: float
    exact_positions: tuple[tuple[Fraction, Fraction], ...]


def _checked_bytes(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f'Контрольная сумма отличается: {path}')
    return data


def _canonical_sha256(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def read_frozen_inputs(protocol):
    p2_dir = HERE.parent / 'holding_allocation_growth_floor'
    transfer_dir = HERE.parent / 'holding_allocation_transfer'
    p2 = json.loads(_checked_bytes(p2_dir / 'result.json', protocol['p2_result_sha256']))
    p2_setup = json.loads(_checked_bytes(p2_dir / 'protocol.json', protocol['p2_protocol_sha256']))
    p2_lock = json.loads(_checked_bytes(p2_dir / 'input_checksums.json', protocol['p2_input_checksums_sha256']))
    source = json.loads(_checked_bytes(transfer_dir / 'input.json', protocol['input_sha256']))
    law_data = _checked_bytes(transfer_dir / 'law.npz', protocol['law_sha256'])
    with np.load(BytesIO(law_data), allow_pickle=False) as archive:
        assert archive.files == ['block_returns']
        law = archive['block_returns']

    tag = protocol['case_id']
    case, = [row for row in p2['cases'] if row['id'] == tag]
    sample = protocol['sample']
    settings = source['scenario']
    contract = protocol['execution_contract']
    assert p2['protocol_sha256'] == protocol['p2_protocol_sha256']
    assert p2['input_checksums_sha256'] == protocol['p2_input_checksums_sha256']
    assert p2_lock[tag] == {'inputs': protocol['input_sha256'], 'law': protocol['law_sha256']}
    assert case['signal'] == source['signal'] == protocol['signal'] and source['execution'] == protocol['execution']
    assert case['evaluation_paths'] == p2_setup['evaluation_paths'] == 4096
    assert case['evaluation_seed'] == settings['evaluation_seed_native'] + p2_setup['evaluation_seed_offset']
    assert case['evaluation_seed'] + case['evaluation_paths'] // sample['chunk_paths'] <= sample['first_seed']
    assert settings['selection_seed'] < sample['first_seed']
    assert all(settings[key] == sample[key] for key in ('horizon_sessions', 'block_sessions', 'chunk_paths'))
    assert settings['evaluation_seed_native'] == sample['native_seed']
    assert source['law_sha256'] == protocol['law_sha256']
    assert law.shape == (sample['law_rows'], sample['law_columns']) and np.isfinite(law).all() and (law > -1).all()
    assert p2['transition_to_money_path_replay'] is False
    assert [row['id'] for row in p2['cases'] if not row['qualifies']] == [tag]
    assert [key for key, met in case['conditions'].items() if not met] == ['lower_mc95_growth_nonnegative']
    previous = case['comparisons'][REFERENCE]['integer_orders']
    assert previous == case['comparisons'][REFERENCE]['same_marked_budget']
    assert previous['mc95_paired_net_log_interval'][0] < 0 < previous['mc95_paired_net_log_interval'][1]

    orders = source['orders']
    names = [order['security_id'] for order in orders]
    marks = [D(order['mark_usd']) for order in orders]
    limits = [D(order['limit_usd']) for order in orders]
    assert len(set(names)) == len(names) == law.shape[1]
    assert all(type(order['quantity']) is int and order['quantity'] > 0 for order in orders)
    assert all(mark > 0 and limit > 0 for mark, limit in zip(marks, limits, strict=True))
    nav, cash = D(source['capital_usd']), D(source['settled_cash_usd'])
    assert nav == cash == D(contract['starting_nav_and_settled_cash_usd']) > 0
    budget = D(contract['marked_budget_usd'])
    assert budget == D(source['baseline_marked_budget_usd']) > 0
    assert source['fee_bps'] == contract['fee_bps']
    fee = D(source['fee_bps']) / 10000
    costs = [limit * (1 + fee) - mark for limit, mark in zip(limits, marks, strict=True)]
    assert min(costs) >= 0
    uniform = [3 * order['quantity'] // 4 for order in orders]
    maximum_marked = max(q * mark for q, mark in zip(uniform, marks, strict=True))
    caps = [min(order['quantity'], int(maximum_marked // mark)) for order, mark in zip(orders, marks, strict=True)]
    assert dict(zip(names, caps, strict=True)) == case['growth_floor_optimization']['lot_caps']
    assert protocol['positive_lots_sha256'][REFERENCE] == source['baseline_positive_lots_sha256']

    portfolios, receipts, vectors = {}, {}, {}
    for key in PACKAGES:
        package = case['packages'][key]
        positive_lots = package['positive_lots']
        assert _canonical_sha256(positive_lots) == protocol['positive_lots_sha256'][key]
        assert positive_lots.keys() <= set(names) and all(type(q) is int and q > 0 for q in positive_lots.values())
        lots = [positive_lots.get(name, 0) for name in names]
        assert all(0 <= q <= cap for q, cap in zip(lots, caps, strict=True))
        marked = sum(q * mark for q, mark in zip(lots, marks, strict=True))
        limit_notional = sum(q * limit for q, limit in zip(lots, limits, strict=True))
        reserve = limit_notional * (1 + fee)
        transition_total = sum(q * cost for q, cost in zip(lots, costs, strict=True))
        assert marked == budget == D(package['marked_usd'])
        assert limit_notional == D(package['limit_notional_usd'])
        assert limit_notional * fee == D(package['fee_usd'])
        assert reserve == D(package['cash_reserved_usd']) <= cash
        assert cash - reserve == D(package['settled_cash_remaining_usd'])
        assert transition_total == reserve - marked and 0 <= transition_total < nav
        vectors[key] = lots
        portfolios[key] = prepare_portfolio(lots, marks, costs, nav)
        receipts[key] = {
            'positive_lots_sha256': protocol['positive_lots_sha256'][key],
            'marked_usd': str(marked), 'limit_notional_usd': str(limit_notional),
            'fee_usd': str(limit_notional * fee), 'transition_cost_usd': str(transition_total),
            'reserved_usd': str(reserve), 'settled_cash_remaining_usd': str(cash - reserve),
        }
    assert vectors[REFERENCE] == uniform and vectors[CANDIDATE] != uniform
    return law, portfolios, receipts


def prepare_portfolio(lots, marks, costs, nav):
    exact_nav = Fraction(nav)
    positions = tuple((q * Fraction(m) / exact_nav, q * Fraction(c) / exact_nav)
                      for q, m, c in zip(lots, marks, costs, strict=True))
    exposure = np.array([float(marked) for marked, _ in positions])
    transition = np.array([float(cost) for _, cost in positions])
    transition_total = float(sum(cost for _, cost in positions))
    return Portfolio(exposure, transition, transition_total, positions)


def path_outcomes(paths, portfolio, threshold):
    increments = -paths * portfolio.exposure
    envelope, _ = core.upper_envelope(np.zeros(len(paths)), increments, 1.0, portfolio.transition)
    full_nav = 1 - portfolio.transition_total + paths @ portfolio.exposure
    assert np.isfinite(full_nav).all() and (full_nav > 0).all()

    # Знак остатка в пороге эквивалентен строгому превышению огибающей
    bound = float(threshold)
    residual = np.maximum(increments + bound * portfolio.transition, 0).sum(axis=1) - bound
    strict = residual > 0
    borderline = abs(residual) <= 1e-12
    for index in np.flatnonzero(borderline):
        # Как в P2, пограничные пути проверяются по точным денежным дробям и данным float пути
        residual_exact = sum(max(0, threshold * cost - marked * Fraction.from_float(float(change)))
                             for change, (marked, cost) in zip(paths[index], portfolio.exact_positions, strict=True))
        strict[index] = residual_exact > threshold
    assert np.array_equal(strict[~borderline], envelope[~borderline] > bound)
    return envelope, np.log(full_nav), strict, int(borderline.sum())


def _seed_schedule(sample):
    first = sample['native_seed'] + sample['seed_offset']
    chunks, r = divmod(sample['paths'], sample['chunk_paths'])
    seeds = list(range(first, first + chunks))
    assert r == 0 and chunks == sample['chunks'] > 0
    assert first == sample['first_seed'] and seeds[-1] == sample['last_seed']
    assert _canonical_sha256(seeds) == sample['seed_schedule_sha256']
    return seeds


def evaluate(law, portfolios, sample, metrics):
    seeds = _seed_schedule(sample)
    paths_count, chunk_size = sample['paths'], sample['chunk_paths']
    diagnostic_size = sample['diagnostic_block_paths']
    assert paths_count % diagnostic_size == 0 and diagnostic_size % chunk_size == 0
    blocks, r = divmod(sample['horizon_sessions'], sample['block_sessions'])
    assert r == 0 and blocks > 0 and metrics['growth_mc_confidence'] == .95
    threshold = Fraction(metrics['strict_loss_threshold'])
    maximum_probability = Fraction(metrics['maximum_strict_exceedance_probability'])
    envelope = {key: np.empty(paths_count) for key in PACKAGES}
    logs = {key: np.empty(paths_count) for key in PACKAGES}
    strict = {key: np.empty(paths_count, dtype=bool) for key in PACKAGES}
    borderline_counts = {key: np.zeros(len(seeds), dtype=np.int64) for key in PACKAGES}
    starts_digest = sha256()

    for index, seed in enumerate(seeds):
        section = slice(index * chunk_size, (index + 1) * chunk_size)
        paths, starts = core.terminal_paths(law, {'seed': seed, 'paths': chunk_size, 'blocks': blocks})
        assert paths.shape == (chunk_size, law.shape[1]) and starts.shape == (chunk_size, blocks)
        starts_digest.update(np.asarray(starts, dtype='<i8').tobytes())
        for key in PACKAGES:
            envelope[key][section], logs[key][section], strict[key][section], borderline_counts[key][index] = (
                path_outcomes(paths, portfolios[key], threshold)
            )

    def summarize(start, stop):
        count = stop - start
        rows = slice(start, stop)
        chunks = slice(start // chunk_size, stop // chunk_size)
        result = {}
        for key in PACKAGES:
            exceedances = int(strict[key][rows].sum())
            result[key] = {
                'envelope_post': {'es': expected_shortfall(envelope[key][rows], metrics['es_confidence'])},
                'strict_exceedance_paths_certified': exceedances,
                'strict_exceedance_probability': exceedances / count,
                'borderline_paths': int(borderline_counts[key][chunks].sum()),
                'risk_gate_passed': Fraction(exceedances, count) <= maximum_probability,
                'mean_net_log_full_execution': float(logs[key][rows].mean()),
            }
        comparison = paired_comparison((result[REFERENCE], logs[REFERENCE][rows]),
                                       (result[CANDIDATE], logs[CANDIDATE][rows]))
        return {'paths': count, 'packages': result, 'comparison': comparison}

    full = summarize(0, paths_count)
    diagnostics = [
        {'first_seed': seeds[start // chunk_size], 'last_seed': seeds[(start + diagnostic_size) // chunk_size - 1],
         **summarize(start, start + diagnostic_size)}
        for start in range(0, paths_count, diagnostic_size)
    ]
    comparison = full['comparison']
    conditions = {
        'lower_mc95_growth_positive': comparison['mc95_paired_net_log_interval'][0] > 0,
        'es99_improves': comparison['es99_reduction'] > 0,
        'risk_gate_passed': full['packages'][CANDIDATE]['risk_gate_passed'],
    }
    return {
        'first_seed': seeds[0], 'last_seed': seeds[-1], 'seed_schedule_sha256': _canonical_sha256(seeds),
        'block_starts_le_i64_sha256': starts_digest.hexdigest(),
        'full_new_sample': full, 'diagnostic_blocks': diagnostics, 'conditions': conditions,
        'conditional_precision_supports_short_cash_test': all(conditions.values()),
    }


def run():
    protocol = json.loads(_checked_bytes(HERE / 'protocol.json', PROTOCOL_SHA256))
    law, portfolios, receipts = read_frozen_inputs(protocol)
    sample = protocol['sample']
    assert (sample['paths'], sample['chunk_paths'], sample['chunks'], sample['diagnostic_block_paths']) == (65536, 256, 256, 16384)
    return {
        'protocol_sha256': PROTOCOL_SHA256, 'case_id': protocol['case_id'], 'signal': protocol['signal'],
        'execution': protocol['execution'], 'horizon_sessions': sample['horizon_sessions'],
        'p2_result_sha256': protocol['p2_result_sha256'], 'input_sha256': protocol['input_sha256'],
        'law_sha256': protocol['law_sha256'], 'p2_transition_to_money_path_replay': False,
        'execution_receipts': receipts, **evaluate(law, portfolios, sample, protocol['metrics']),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=HERE / 'result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with threadpool_limits(limits=1, user_api='blas'):
        result = run()
    payload = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    if args.check:
        if args.output.read_bytes() != payload:
            raise ValueError(f'Повторный расчет отличается от сохраненного: {args.output}')
    else:
        args.output.write_bytes(payload)
    print(sha256(payload).hexdigest())


if __name__ == '__main__':
    main()
