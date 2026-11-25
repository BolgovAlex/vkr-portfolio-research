"""Проверяет опубликованные агрегаты и повторяет семь категорических расчетов."""

import json
from pathlib import Path

from patterns import counts


def verify(report):
    rows = report['signals']
    selected = [row for row in rows if 'counts' in row]
    assert len({(row['signal'], row['confidence'], row['method']) for row in rows}) == len(rows) == 48
    assert len(selected) == 36 and sum(row['orders'] for row in selected) == 455
    assert sum(row['buys'] > 0 and row['sales'] > 0 for row in selected) == 30
    between = complete = above = replayed = 0
    for row in selected:
        assert row['design_paths'] == 768 and row['independent_paths'] == 4096
        assert row['buys'] + row['sales'] == row['orders']
        declared = row['counts']
        sketch = row['categorical_replay']
        if sketch is not None:
            assert (sketch['orders'], sketch['scenarios']) == (row['orders'], row['independent_paths'])
            assert counts(sketch) == declared
            replayed += 1
        else:
            assert not any(declared.values())
        assert 0 <= declared['four_fixed'] <= declared['static'] <= declared['first_close'] <= declared['full_path_information']
        assert declared['full_path_information'] == row['full_path_risk']['breach_paths']
        assert declared['full_path_information'] <= row['maximum_allowed_breach_paths']
        assert max(row['full_path_risk'][field] for field in ('es', 'var_upper_95')) <= row['loss_limit']
        for field in ('static', 'first_close'):
            assert 0 <= row['validation_breaches_of_frozen_witness'][field] <= declared[field]
        above += int(declared['static'] > declared['four_fixed'])
        between += int(declared['first_close'] > declared['static'])
        complete += int(declared['full_path_information'] > declared['first_close'])
    result = {'signals': len(rows), 'packets': len(selected), 'replayed': replayed,
              'strict_improvements_in_max_over_previous_class': [above, between, complete]}
    assert (replayed, above, between, complete) == (7, 6, 1, 2)
    return result


if __name__ == '__main__':
    evidence = Path(__file__).resolve().with_name('evidence.json')
    print(json.dumps(verify(json.loads(evidence.read_text())), ensure_ascii=False))
