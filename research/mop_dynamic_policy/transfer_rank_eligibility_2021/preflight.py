"""Export 31 August candidates and as-of-signal volatility from S04 and S02."""

import argparse
from datetime import date
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version

import numpy as np

from research.mop_dynamic_policy.transfer_inputs_2021 import run as transfer, source
from tools.s09 import m03_long_common as common
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
SIGNAL = date(2021, 8, 31)
TRANSFER = transfer.HERE / 'result.json'


def calculate():
    reference = load_json(TRANSFER)['signals'][str(SIGNAL)]
    next_session = date.fromisoformat(reference['execution'])
    rule = load_json(transfer.RULE)
    tape, support = source.source_tape(SIGNAL, next_session, rule)
    frame = tape[2][SIGNAL]
    names, history = support[SIGNAL]
    if (set(tape[2]) != {SIGNAL} or history.shape != (reference['history_sessions'], len(names))
            or not np.isfinite(history).all() or not (history > 0).all()
            or len(names) != reference['eligible_ids']):
        raise ValueError('Ожидалась исходная теплая база S04 и S02 на один сигнал')
    volatility = 'volatility_63_annualized'
    ranked = frame.loc[frame.security_id.isin(names), ['security_id', volatility]]
    if ranked.security_id.duplicated().any() or set(ranked.security_id) != set(names):
        raise ValueError('Расходятся ключи сигнальной рамки и теплой базы')
    ranked = ranked.loc[np.isfinite(ranked[volatility]) & ranked[volatility].gt(0)].sort_values([volatility, 'security_id'])
    candidates = [{'security_id': issue, volatility: float(value)}
                  for issue, value in ranked.itertuples(index=False, name=None)]
    baseline = [row['security_id'] for row in candidates[:16]]
    if baseline != reference['basket']['ids']:
        raise ValueError('Первые 16 теплых кандидатов расходятся с исходной корзиной')
    paths = (TRANSFER, transfer.RULE, Path(__file__), Path(source.__file__), Path(common.__file__),
             common.gate.released.MANIFEST, HERE / 'PROTOCOL.md')
    return {'signal_date': str(SIGNAL), 'warm_ids': len(names), 'warm_sessions': history.shape[0],
            'candidates': candidates, 'baseline_basket_in_volatility_order': baseline,
            'inputs': [file_info(path) for path in paths],
            'runtime': {'python': python_version(), **{name: version(name) for name in ('numpy', 'pandas', 'pyarrow')}}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    if args.check:
        if content != (HERE / 'candidates.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Допуск S04 и теплая база S02 расходятся с candidates.json\n')
        print('Сигнальная база, волатильность и прежняя корзина совпали')
    else:
        args.output.write_text(content, encoding='utf-8')


if __name__ == '__main__':
    main()
