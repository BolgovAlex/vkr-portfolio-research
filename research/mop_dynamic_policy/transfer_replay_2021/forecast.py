"""Freeze two conditional 2021 holder forecasts on the verified common baskets."""

import argparse
from datetime import date
import json
from importlib.metadata import version
from pathlib import Path
from platform import python_version

from research.mop_dynamic_policy.holder_bridge.verify import FEATURES, HOLDERS
from research.mop_dynamic_policy.joint_rank_pilot.verify import fit_holder
from research.mop_dynamic_policy.monthly_rank_tape.verify import digest
from research.mop_dynamic_policy.quantile_ml.verify import VERSIONS


HERE = Path(__file__).resolve().parent
INPUTS = HERE.parent / 'transfer_inputs_2021/result.json'
SIGNALS = ('2020-12-31', '2021-01-29')
RESULT = HERE / 'forecasts.json'


def calculate():
    versions = {name: version(name) for name in VERSIONS}
    if python_version() != '3.12.16' or versions != VERSIONS:
        raise ValueError('Нужны закрепленные версии обучения S05')
    audited = json.loads(INPUTS.read_text(encoding='utf-8'))['signals']
    records = {}
    for signal in SIGNALS:
        row = audited[signal]
        ids = sorted(row['basket']['ids'])
        fit = fit_holder(ids, date.fromisoformat(signal))
        if (fit['training_rows'] != row['holder_training']['training_rows']
                or str(fit['last_train_exit']) != row['holder_training']['latest_outcome']):
            raise ValueError(f'Обучающая выборка отличается от аудита входов {signal}')
        records[signal] = {
            'ids': ids, 'training_rows': fit['training_rows'], 'training_dates': fit['training_dates'],
            'last_train_exit': fit['last_train_exit'].isoformat(),
            'forecasts': {name: values.tolist() for name, values in fit['forecast'].items()},
        }
    inputs = (INPUTS, FEATURES, HOLDERS, HERE / 'PROTOCOL.md', Path(__file__))
    return {'sha256': {path.name: digest(path) for path in inputs}, 'versions': versions, 'signals': records}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2) + '\n'
    if not check:
        print(content, end='')
    elif content != RESULT.read_text(encoding='utf-8'):
        parser.exit(1, 'Прогнозы для счета 2021 разошлись с квитанцией\n')
    else:
        print('Два прогноза для счета 2021 совпали')


if __name__ == '__main__':
    main()
