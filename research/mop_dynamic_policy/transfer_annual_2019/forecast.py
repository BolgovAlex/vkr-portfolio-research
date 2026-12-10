"""Freeze the common historical and boosted holder forecasts for 2019."""

import argparse
from datetime import date
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version

from research.mop_dynamic_policy.holder_bridge.verify import FEATURES, HOLDERS
from research.mop_dynamic_policy.joint_rank_pilot.verify import fit_holder
from research.mop_dynamic_policy.monthly_rank_tape.verify import digest
from research.mop_dynamic_policy.quantile_ml.verify import VERSIONS


HERE = Path(__file__).resolve().parent
MOP = HERE.parent
AUDIT = MOP / 'transfer_inputs_2019/result.json'
RANKS = MOP / 'transfer_ranks_2019/result.json'


def calculate():
    versions = {name: version(name) for name in VERSIONS}
    if python_version() != '3.12.16' or versions != VERSIONS:
        raise ValueError('Нужна закрепленная среда обучения S05')
    tape = json.loads(RANKS.read_text(encoding='utf-8'))
    if tape['inputs']['2019_audit'] != digest(AUDIT):
        raise ValueError('Составы рангов не соответствуют допуску')
    signals = {}
    for stamp, rank in tape['signals'].items():
        day = date.fromisoformat(stamp)
        if rank['matched'] != 60:
            raise ValueError(f'Неполная матрица рангов {stamp}')
        fit = fit_holder(rank['ids'], day)
        signals[stamp] = {
            'ids': rank['ids'], 'training_rows': fit['training_rows'], 'training_dates': fit['training_dates'],
            'last_train_exit': str(fit['last_train_exit']),
            'forecasts': {label: values.tolist() for label, values in fit['forecast'].items()},
        }
    return {
        'inputs': {str(path.relative_to(HERE.parent.parent)): digest(path)
                   for path in (AUDIT, RANKS, FEATURES, HOLDERS, HERE / 'PROTOCOL.md', Path(__file__))},
        'versions': versions, 'signals': signals,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'forecasts.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Годовые прогнозы 2019 разошлись с квитанцией\n')
    else:
        print('12 прогнозов для счета 2019 совпали')


if __name__ == '__main__':
    main()
