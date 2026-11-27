"""Нижняя граница потребности в доказательствах исполнимого закрытия S01."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix

from research.completion.s01_48_source_admission import audit as reference
from research.completion.s01_monthly_paths.audit import csv_text, frozen_rosters


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TRADES = reference.HERE / 'trade_issue_rows.csv'


def certified_cells(schedules, rosters):
    cells = defaultdict(dict)
    side_keys = set()
    with TRADES.open(newline='') as stream:
        for row in csv.DictReader(stream):
            signal, issue = row['signal'], row['security_id']
            day, side = row['session'], row['side_of_interval']
            assert side in {'entry', 'exit'}
            assert day == schedules[signal][0 if side == 'entry' else -1]
            assert issue in rosters[signal]
            assert Decimal(row['price_usd']) > 0 and int(row['volume']) > 0
            witness = row['market_trade_ids'], row['price_usd'], row['volume']
            assert witness[0] and cells[day].setdefault(issue, witness) == witness
            side_key = signal, side, issue
            assert side_key not in side_keys
            side_keys.add(side_key)
    return {day: set(issues) for day, issues in cells.items()}, len(side_keys)


def minimum_gap(pools, boundaries, known, width):
    """Поток через месяцы, одна единица на выпуск, стоимость новых граничных свидетельств."""
    assert len(boundaries) == len(pools) + 1 and pools and all(len(pool) >= width > 0 for pool in pools)
    assert len(set(boundaries)) == len(boundaries)
    # У выпуска отдельные вход и выход, чтобы одна дуга ограничивала его емкость.
    node = 2
    layers, hold_arcs = [], []
    edges = []
    for pool in pools:
        layer, holding = {}, {}
        for issue in sorted(pool):
            layer[issue] = (node, node + 1)
            holding[issue] = len(edges)
            edges.append((node, node + 1, 0))
            node += 2
        layers.append(layer)
        hold_arcs.append(holding)

    first = known.get(boundaries[0], set())
    last = known.get(boundaries[-1], set())
    edges.extend((0, inbound, int(issue not in first)) for issue, (inbound, _) in layers[0].items())
    edges.extend((outbound, 1, int(issue not in last)) for issue, (_, outbound) in layers[-1].items())
    for day, left, right in zip(boundaries[1:-1], layers[:-1], layers[1:], strict=True):
        seen = known.get(day, set())
        hub = node
        node += 1
        edges.extend((outbound, hub, int(issue not in seen)) for issue, (_, outbound) in left.items())
        edges.extend((hub, inbound, int(issue not in seen)) for issue, (inbound, _) in right.items())
        edges.extend(
            (outbound, right[issue][0], int(issue not in seen))
            for issue, (_, outbound) in left.items() if issue in right
        )

    tails, heads, cost = np.asarray(edges, dtype=np.int64).T
    index = np.arange(len(edges))
    incidence = coo_matrix(
        (np.tile([1, -1], len(edges)), (np.column_stack((tails, heads)).ravel(), np.repeat(index, 2))),
        shape=(node, len(edges)),
    ).tocsr()
    supply = np.zeros(node, dtype=np.int64)
    supply[0], supply[1] = width, -width
    result = linprog(cost, A_eq=incidence, b_eq=supply, bounds=(0, 1), method='highs-ds')
    if not result.success:
        raise ValueError(f'Не решена задача о нижней границе: {result.message}')

    # Равные целочисленные стоимости прямого и двойственного допустимых решений.
    flow = np.rint(result.x).astype(np.int64)
    potential = np.rint(result.eqlin.marginals).astype(np.int64)
    upper = np.rint(result.upper.marginals).astype(np.int64)
    assert np.all((flow >= 0) & (flow <= 1)) and np.array_equal(incidence @ flow, supply)
    assert np.all(upper <= 0) and np.all(incidence.T @ potential + upper <= cost)
    optimum = int(cost @ flow)
    assert optimum == int(supply @ potential + upper.sum())

    selected = [{issue for issue, arc in arc_indexes.items() if flow[arc]} for arc_indexes in hold_arcs]
    assert all(len(issues) == width for issues in selected)
    unions = [selected[0], *(a | b for a, b in zip(selected[:-1], selected[1:], strict=True)), selected[-1]]
    needs = {day: len(issues - known.get(day, set())) for day, issues in zip(boundaries, unions, strict=True)}
    assert sum(needs.values()) == optimum
    return optimum, needs


def audit():
    freeze, months, rosters = frozen_rosters(ROOT)
    schedules, calendar = reference.schedules_from_calendar(months)
    groups = reference.groups_for_signals(ROOT, months, rosters)
    known, side_rows = certified_cells(schedules, rosters)
    results = []
    by_boundary = {}
    for count in (len(schedules) - 1, len(schedules)):
        selected = list(schedules)[:count]
        dates = [schedules[signal][0] for signal in selected] + [schedules[selected[-1]][-1]]
        assert all(schedules[signal][-1] == dates[i + 1] for i, signal in enumerate(selected))
        for scope in ('all_ids', 'pre_signal'):
            width = freeze['minimum_primary_width']
            pools = [groups[signal][scope] for signal in selected]
            solution, example = minimum_gap(pools, dates, known, width)
            neighbors = [pools[:1], *([a, b] for a, b in zip(pools[:-1], pools[1:], strict=True)), pools[-1:]]
            independent_floor = {
                day: max(max(0, width - len(pool & known.get(day, set()))) for pool in adjacent)
                for day, adjacent in zip(dates, neighbors, strict=True)
            }
            assert all(independent_floor[day] <= example[day] for day in dates)
            if count == len(schedules):
                for i, day in enumerate(dates):
                    item = by_boundary.setdefault(day, {
                        'session': day, 'closing_signal': selected[i - 1] if i else None,
                        'opening_signal': selected[i] if i < count else None,
                        'observed_issue_sessions': len(known.get(day, set())),
                        'terminal_diagnostic': i == count,
                    })
                    item[f'{scope}_separate_lower_bound'] = independent_floor[day]
            results.append({
                'signals': count, 'scope': scope, 'boundary_dates': len(dates), 'width': width,
                'last_boundary': dates[-1], 'known_issue_sessions': sum(len(known.get(day, set())) for day in dates),
                'known_boundary_sessions': sum(day in known for day in dates),
                'sum_of_separate_boundary_lower_bounds': sum(independent_floor.values()),
                'joint_minimum_additional_issue_sessions': solution,
                'additional_from_common_issue_sets': solution - sum(independent_floor.values()),
            })
    return results, list(by_boundary.values()), {
        'reference_calendar_revision': calendar['base_revision'],
        'market_witnesses_sha256': sha256(TRADES.read_bytes()).hexdigest(),
        'observed_market_witness_signal_rows': side_rows,
        'observed_unique_market_witnesses': sum(map(len, known.values())),
        'strict_months_in_frozen_release': sum(
            int(row['strict_execution_cash_paths']) >= freeze['minimum_primary_width'] for row in months.values()),
        'portfolio_or_forecast_outcomes_read': False,
        'quantity_considered': 'additional certified issue-session closing evidence records',
        'certificate': 'equal integer feasible primal and dual objective in each boundary-flow solve',
        'results': results,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rows, by_boundary, evidence = audit()
    outputs = {
        'by_scope.csv': csv_text(rows),
        'by_boundary.csv': csv_text(by_boundary),
        'evidence.json': json.dumps(evidence, ensure_ascii=False, indent=2) + '\n',
    }
    for name, payload in outputs.items():
        path = HERE / name
        if args.check:
            if path.read_text() != payload:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(payload)
    for row in rows:
        print(row['signals'], row['scope'], row['joint_minimum_additional_issue_sessions'])


if __name__ == '__main__':
    main()
