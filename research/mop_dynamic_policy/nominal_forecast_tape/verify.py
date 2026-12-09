"""Freeze aligned holder return forecasts for the 12 S09 portfolio signals."""

import argparse
import hashlib
import json
from datetime import date
from importlib.metadata import version
from platform import python_version
from pathlib import Path

from research.mop_dynamic_policy.holder_bridge.verify import FEATURES, HOLDERS
from research.mop_dynamic_policy.joint_rank_pilot.verify import fit_holder
from research.mop_dynamic_policy.quantile_ml.verify import VERSIONS


HERE = Path(__file__).resolve().parent
RANK_TAPE = HERE.parent / 'monthly_rank_tape/result.json'


def calculate():
    versions = {name: version(name) for name in VERSIONS}
    if python_version() != '3.12.16' or versions != VERSIONS:
        raise ValueError(f'Требуются Python 3.12.16 и {VERSIONS}, установлены {python_version()} и {versions}')
    signals = json.loads(RANK_TAPE.read_text(encoding='utf-8'))['signals']
    result = {}
    for signal, rank_data in signals.items():
        ids = rank_data['ids']
        fit = fit_holder(ids, date.fromisoformat(signal))
        result[signal] = {
            'ids': ids,
            'training_rows': fit['training_rows'],
            'training_dates': fit['training_dates'],
            'last_train_exit': fit['last_train_exit'].isoformat(),
            'forecasts': {name: quantiles.tolist() for name, quantiles in fit['forecast'].items()},
        }
    return {
        'input_sha256': {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                         for path in (FEATURES, HOLDERS, RANK_TAPE, HERE / 'PROTOCOL.md')},
        'versions': versions,
        'signals': result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, indent=2) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Набор прогнозов расходится с result.json\n')
        print('Прогнозы меток держателя на 12 сигналах совпали')
    else:
        print(content, end='')


if __name__ == '__main__':
    main()
