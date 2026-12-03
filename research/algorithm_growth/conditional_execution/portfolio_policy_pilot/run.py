"""Повтор выбора объема покупки на зафиксированных сигнальных состояниях М05."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.portfolio_policy_pilot.decision import evaluate


HERE = Path(__file__).resolve().parent
STATE_FIELDS = (
    'names', 'holdings', 'marks', 'orders', 'nav', 'settled_cash', 'fee_bps', 'known_unsold_excess',
)
SAMPLES = ('design', 'evaluation')
SAMPLE_COUNTS = {'design': 768, 'evaluation': 4096}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def check_causal_pairs(cases, paths, pairs):
    checked = []
    for first, second in pairs:
        left, right = cases[first], cases[second]
        if (left['signal'] != right['signal']
                or any(left[key] != right[key] for key in STATE_FIELDS)
                or left.get('missing_return_support', []) != right.get('missing_return_support', [])):
            raise ValueError(f'Будущая маска меняет предторговое состояние: {first}, {second}')
        if any(not np.array_equal(paths[f'{first}_{part}'], paths[f'{second}_{part}']) for part in SAMPLES):
            raise ValueError(f'Будущая маска меняет сценарии сигнала: {first}, {second}')
        checked.append({'signal': left['signal'], 'cases': [first, second]})
    return checked


def chosen_on_evaluation(chosen, candidates):
    if chosen is None:
        return None
    matching = [candidate for candidate in candidates
                if all(candidate[key] == chosen[key] for key in ('label', 'action', 'buy_fraction', 'orders'))]
    if len(matching) != 1:
        raise ValueError('Не найден единый проверочный пакет для замороженного решения')
    return matching[0]


def risk_paths(matrix, case, part, bound_only):
    names = case['names']
    missing = set(case.get('missing_return_support', []))
    supported = [pos for pos, name in enumerate(names) if name not in missing]
    if not missing.issubset(names) or matrix.shape != (SAMPLE_COUNTS[part], len(supported)):
        raise ValueError(f'Состав сценарной матрицы изменился: {case["id"]}, {part}')
    if not missing:
        return matrix
    if not bound_only or any(lots > 0 for _, lots, _ in case['orders']):
        raise ValueError('Без полных рыночных путей поддерживается лишь граница для продаж')
    # Количество акций после каждой допустимой доли продажи неотрицательно.
    # При меньшей выплате конечный NAV уменьшается, а NAV исполнения фиксирован.
    stress = np.full((len(matrix), len(names)), -1.0)
    stress[:, supported] = matrix
    return stress


def run(inputs_path, paths_path, bound_only=False):
    inputs = json.loads(inputs_path.read_bytes())
    protocol_bytes = (HERE / 'protocol.json').read_bytes()
    protocol_hash = sha256(protocol_bytes).hexdigest()
    book = json.loads(protocol_bytes)['book']
    path_hash = digest(paths_path)
    if inputs['protocol_sha256'] != protocol_hash or inputs['paths_sha256'] != path_hash:
        raise ValueError('Хеш зафиксированного протокола или путей изменился')
    cases = {case['id']: case for case in inputs['cases']}
    if not cases or len(cases) != len(inputs['cases']):
        raise ValueError('Повтор требует непустого набора неповторяющихся состояний')
    primary = {case['branch'] for case in cases.values() if case['signal'] == book['primary_signal']}
    if not set(book['branches']).issubset(primary):
        raise ValueError('Нет обеих исходных веток основного сигнала')
    results = []
    with np.load(paths_path, allow_pickle=False) as paths, threadpool_limits(limits=1):
        expected = {f'{key}_{part}' for key in cases for part in SAMPLES}
        if set(paths.files) != expected:
            raise ValueError('Состав рынков и выборок отличается от входной квитанции')
        paired = check_causal_pairs(cases, paths, inputs['causal_pairs'])
        for key, case in cases.items():
            samples = {part: risk_paths(paths[f'{key}_{part}'], case, part, bound_only) for part in SAMPLES}
            kwargs = {name: case[name] for name in STATE_FIELDS}
            design = evaluate(samples['design'], **kwargs)
            validation = evaluate(samples['evaluation'], **kwargs)
            selected = design['selected']
            result = {
                'id': key,
                'signal': case['signal'],
                'branch': case['branch'],
                'known_unsold_excess': case['known_unsold_excess'],
                'missing_return_support': case.get('missing_return_support', []),
                'risk_basis': ('upper_bound_over_missing_nonnegative_payoffs'
                               if case.get('missing_return_support') else 'scenario_law'),
                'sample_counts': {part: len(matrix) for part, matrix in samples.items()},
                'design': design,
                'evaluation_of_fixed_action': chosen_on_evaluation(selected, validation['candidates']),
            }
            results.append(result)
    by_id = {result['id']: result for result in results}
    for pair in paired:
        left, right = [by_id[key] for key in pair['cases']]
        for name in ('design', 'evaluation_of_fixed_action'):
            if left[name] != right[name]:
                raise ValueError(f'Будущая маска меняет решение: {pair}')
    return {
        'protocol_sha256': protocol_hash,
        'inputs_sha256': digest(inputs_path),
        'paths_sha256': path_hash,
        'checked_causal_pairs': paired,
        'cases': results,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, default=HERE / 'inputs.json')
    parser.add_argument('--paths', type=Path, default=HERE / 'terminal_returns.npz')
    parser.add_argument('--output', type=Path, default=HERE / 'result.json')
    parser.add_argument('--bound-only', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run(args.inputs, args.paths, bound_only=args.bound_only)
    body = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    if args.check:
        if args.output.read_bytes() != body:
            raise ValueError('Изменился результат зафиксированного пилота')
    else:
        args.output.write_bytes(body)
    print(json.dumps({
        'cases': len(result['cases']),
        'causal_pairs': len(result['checked_causal_pairs']),
        'sha256': sha256(body).hexdigest(),
    }))


if __name__ == '__main__':
    main()
