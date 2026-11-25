"""Пересчет счетчиков по двоичным рисункам превышений без цен и котировок."""

import numpy as np


def export_patterns(offset, increment, cells, grouped_masks):
    possible = offset + np.maximum(increment, 0.).sum(axis=1) > 0.
    count = int(possible.sum())
    assert count < 64  # В наблюдаемом аудите максимум 16 потенциальных превышений
    width = increment.shape[1]
    assert width <= 20
    base, deltas = offset[possible], increment[possible]
    weight = np.left_shift(np.uint64(1), np.arange(count, dtype=np.uint64))
    bits = np.arange(width, dtype=np.uint64)
    masks = set()
    for left in range(0, 1 << width, 4096):
        numbers = np.arange(left, min(left + 4096, 1 << width), dtype=np.uint64)
        selected = (((numbers[:, None] >> bits) & 1) != 0).astype(float)
        rows = (base + selected @ deltas.T > 0.) @ weight
        masks.update(map(int, rows.tolist()))
    canonical = (base + grouped_masks.astype(float) @ deltas.T > 0.) @ weight
    return {'orders': width, 'scenarios': len(offset), 'active_cells': cells[possible].tolist(),
            'patterns': sorted(masks), 'canonical_patterns': canonical.tolist()}


def counts(record):
    cells = record['active_cells']
    full = (1 << len(cells)) - 1
    models = record['patterns']
    original = record['canonical_patterns']
    assert 0 < record['scenarios'] and len(cells) <= record['scenarios']
    assert len(original) == 4 and len(models) <= 1 << record['orders']
    assert models and all(0 <= mask <= full for mask in models) and set(original) <= set(models)
    by_cell = {label: sum(1 << i for i, cell in enumerate(cells) if cell == label) for label in set(cells)}
    covered = 0
    for mask in models:
        covered |= mask
    assert covered == full
    return {
        'four_fixed': max(mask.bit_count() for mask in original),
        'static': max(mask.bit_count() for mask in models),
        'first_close': sum(max((mask & bitset).bit_count() for mask in models) for bitset in by_cell.values()),
        'full_path_information': covered.bit_count(),
    }
