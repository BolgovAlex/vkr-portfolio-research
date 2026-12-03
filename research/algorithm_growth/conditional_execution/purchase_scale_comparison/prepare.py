"""Подготовить зафиксированные заявки, состояния и пути для сравнения масштабов."""

from argparse import ArgumentParser
from decimal import Decimal as D, localcontext
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

from research.algorithm_growth.conditional_execution.portfolio_policy_pilot.run import check_causal_pairs
from research.algorithm_growth.conditional_execution.valuation_only_signal import run as diagnostic
from tools.s09.growth_preflight_policies import draw_sets


HERE = Path(__file__).resolve().parent
CAPTURE = diagnostic.capture


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, default=str) + '\n').encode()


def replay_context(reference):
    original_augment = diagnostic.augment
    captured = []

    def observe(context, adjusted_closes, config, rule, selection_seed):
        extended, receipt = original_augment(context, adjusted_closes, config, rule, selection_seed)
        names, _, law, _, _, paths, start_hash = extended
        captured.append((names, law, paths[:, -1, :].copy(), config, selection_seed, start_hash))
        return extended, receipt

    with patch.object(diagnostic, 'augment', observe):
        reproduced = diagnostic.run()
    if json_bytes(reproduced) != reference or len(captured) != 1:
        raise ValueError('Исходная диагностика заявок изменилась')
    return captured[0]


def refused_excess(prior, target, marks, orders):
    sales = {key: -qty for key, qty, _ in orders if qty < 0}
    excess = {}
    with localcontext() as money:
        money.prec = 40
        nav = D(prior['nav'])
        for refusal in prior['known_refusals']:
            key = refusal['security_id']
            held = prior['holdings'].get(key, 0)
            target_quantity = int(nav * D(target.get(key, 0)) / D(marks[key]))
            above_target = max(held - target_quantity, 0)
            if above_target != sales.get(key, 0):
                raise ValueError(f'Текущий объем продажи {key} не совпадает с исходной целью')
            retained = min(refusal['excess_from_refused_sale'], above_target)
            if retained:
                excess[key] = retained
        value = sum((qty * D(marks[key]) for key, qty in excess.items()), D(0))
    return excess, format(value, 'f')


def build_case(prior, observed, names, security):
    treatment = observed['valuation_only']
    orders = [[key, CAPTURE.whole_lots(qty), str(limit)] for key, qty, limit in treatment['orders']]
    members = prior['holdings'].keys() | {key for key, _, _ in orders}
    columns = [index for index, key in enumerate(names) if key in members]
    roster = [names[index] for index in columns]
    if set(roster) != members or security not in prior['holdings'] or security not in roster:
        raise ValueError('В книге или сценариях отсутствует удерживаемый выпуск')
    marks = {key: observed['valuation_marks_usd'][key] for key in roster}
    if (any(marks[key] != mark for key, mark in prior['marks'].items())
            or D(observed['fee_rate']) * 10000 != D(prior['fee_bps'])
            or any(key == security and qty > 0 for key, qty, _ in orders)):
        raise ValueError('Изменились отметки, комиссия или допуск удерживаемой бумаги')
    excess, value = refused_excess(prior, treatment['target'], marks, orders)
    case = {
        'id': prior['id'],
        'branch': prior['branch'],
        'signal': prior['signal'],
        'names': roster,
        'holdings': prior['holdings'],
        'marks': marks,
        'orders': orders,
        'nav': prior['nav'],
        'settled_cash': prior['settled_cash'],
        'fee_bps': prior['fee_bps'],
        'known_unsold_excess': bool(excess),
        'known_refusal_excess_shares': excess,
        'excess_value_usd': value,
        'source_trace_sha256': prior['source_trace_sha256'],
    }
    return case, columns


def prepare(protocol_path):
    protocol_bytes = protocol_path.read_bytes()
    protocol = json.loads(protocol_bytes)
    reference = (diagnostic.HERE / 'result.json').read_bytes()
    result = json.loads(reference)
    reference_sha = sha256(reference).hexdigest()
    prior_bytes = (diagnostic.PILOT / 'bound_inputs.json').read_bytes()
    prior = json.loads(prior_bytes)
    prior_sha = sha256(prior_bytes).hexdigest()
    causal_pairs = [protocol['causal_pair']]
    if (reference_sha != protocol['submitted_package_sha256']
            or result['pilot_inputs_sha256'] != prior_sha
            or prior['protocol_sha256'] != protocol['rule_protocol_sha256']
            or prior['causal_pairs'] != causal_pairs
            or not result['pair_12_pair_13_equal']):
        raise ValueError('Не совпали замороженные источники или причинная пара')

    _, _, _, native_seeds = diagnostic.replay.STRESS.annual.execution_settings(
        diagnostic.replay.paired.load_json(diagnostic.replay.STRESS.PROTOCOL),
    )
    names, law, terminal, config, design_seed, start_hash = replay_context(reference)
    index = design_seed - native_seeds['selection_seed']
    offset = protocol['evaluation_seed_offset']
    if not isinstance(offset, int) or offset != 1_000_000:
        raise ValueError('Не совпал замороженный сдвиг seed проверки')
    seeds = {**native_seeds, 'evaluation_seed': native_seeds['evaluation_seed'] + offset}
    evaluation_seed = seeds['evaluation_seed'] + 100 * index
    if (config['selection_paths'] != 768 or config['evaluation_paths'] != 4096
            or start_hash != result['augmentation']['extended_selection_starts_sha256']):
        raise ValueError('Изменились старты или размеры исходных выборок')

    cases, arrays = [], {}
    for source in prior['cases']:
        if (source['signal'] != protocol['signal'] or source['paths']['design_seed'] != design_seed
                or source['paths']['evaluation_seed'] + offset != evaluation_seed):
            raise ValueError('Исходная дата или seeds не совпали с режимом книги')
        key = source['id']
        case, columns = build_case(source, result['cases'][key], names, result['augmentation']['security_id'])
        design, evaluation, draw_hash = draw_sets(law[:, columns], config, seeds, index)
        if (draw_hash != start_hash or draw_hash != source['gate_selection_draws_sha256']
                or design.shape != (768, len(columns)) or evaluation.shape != (4096, len(columns))
                or not np.isfinite(design).all() or not np.isfinite(evaluation).all()):
            raise ValueError('Не совпала опора сценариев или испорчены доходности')
        np.testing.assert_allclose(design, terminal[:, columns], rtol=4e-12, atol=1e-12)
        arrays[f'{key}_design'] = design
        arrays[f'{key}_evaluation'] = evaluation
        cases.append(case)

    by_id = {case['id']: case for case in cases}
    if len(by_id) != len(cases) or set(by_id) != set(protocol['primary_cases']) | set(protocol['causal_pair']):
        raise ValueError('Не совпал состав замороженных веток')
    check_causal_pairs(by_id, arrays, causal_pairs)
    for left, right in causal_pairs:
        if by_id[left]['known_refusal_excess_shares'] != by_id[right]['known_refusal_excess_shares']:
            raise ValueError('Будущая маска меняет наблюдаемый остаток')

    archive = BytesIO()
    np.savez_compressed(archive, **arrays)
    path_bytes = archive.getvalue()
    manifest = {
        'protocol_sha256': sha256(protocol_bytes).hexdigest(),
        'paths_sha256': sha256(path_bytes).hexdigest(),
        'submitted_package_revision': protocol['submitted_package_revision'],
        'submitted_package_sha256': reference_sha,
        'pilot_inputs_sha256': prior_sha,
        'rule_protocol_sha256': prior['protocol_sha256'],
        'source_replay_revision': prior['source_replay_revision'],
        'prefix_sha256': prior['prefix_sha256'],
        'causal_pairs': causal_pairs,
        'scenarios': {
            'design_seed': design_seed,
            'evaluation_seed': evaluation_seed,
            'evaluation_seed_offset': offset,
            'sample_counts': {'design': config['selection_paths'], 'evaluation': config['evaluation_paths']},
            'selection_starts_sha256': start_hash,
            'augmented_law_sha256': CAPTURE.sha_array(law),
            'augmented_roster_count': len(names),
        },
        'cases': cases,
    }
    return json_bytes(manifest), path_bytes


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--protocol', type=Path, default=HERE / 'protocol.json')
    parser.add_argument('--out', type=Path, default=HERE)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    inputs, paths = prepare(args.protocol)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, body in (('inputs.json', inputs), ('terminal_returns.npz', paths)):
        path = args.out / name
        if args.check:
            if path.read_bytes() != body:
                raise ValueError(f'Изменился {name}')
        else:
            path.write_bytes(body)
        print(f'{name} {sha256(body).hexdigest()}')


if __name__ == '__main__':
    main()
