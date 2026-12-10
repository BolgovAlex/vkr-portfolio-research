"""Fit the frozen holder forecasts for the 12 complete shared 2021 rank matrices."""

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
AUDIT = HERE.parent / 'transfer_inputs_2021/result.json'
BASE_RANKS = HERE.parent / 'transfer_ranks_2021/result.json'
FULL_HISTORY = HERE.parent / 'transfer_rank_eligibility_2021/result.json'
REPLACED = '2021-08-31'


def selected_ranks():
    baseline = json.loads(BASE_RANKS.read_text(encoding='utf-8'))['signals']
    improved = json.loads(FULL_HISTORY.read_text(encoding='utf-8'))['signals']
    if list(improved) != [REPLACED] or baseline[REPLACED]['matched'] >= 60:
        raise ValueError('Ожидалась отдельно подтвержденная замена при неполной истории')
    selected = baseline | improved
    if (len(selected) != 12 or any(row['matched'] != 60 for row in selected.values())
            or any(len(set(row['ids'])) != 16 for row in selected.values())):
        raise ValueError('Не все 12 входов имеют ровно 60 полных интервалов и 16 выпусков')
    return selected


def calculate():
    versions = {name: version(name) for name in VERSIONS}
    if python_version() != '3.12.16' or versions != VERSIONS:
        raise ValueError('Нужны закрепленные версии обучения S05')
    readiness = json.loads(AUDIT.read_text(encoding='utf-8'))['signals']
    records = {}
    for day, ranks in selected_ranks().items():
        ids = ranks['ids']
        signal = date.fromisoformat(day)
        fit = fit_holder(ids, signal)
        reference = readiness[day]['holder_training']
        if (reference['training_rows'] != fit['training_rows']
                or reference['latest_outcome'] != str(fit['last_train_exit'])):
            raise ValueError(f'Поддержка общего обучения отличается от приема входов {day}')
        records[day] = {'ids': ids, 'training_rows': fit['training_rows'],
                        'training_dates': fit['training_dates'], 'last_train_exit': str(fit['last_train_exit']),
                        'forecasts': {name: values.tolist() for name, values in fit['forecast'].items()}}
    return {'versions': versions, 'inputs': {path.relative_to(HERE.parent.parent).as_posix(): digest(path)
            for path in (AUDIT, BASE_RANKS, FULL_HISTORY, FEATURES, HOLDERS, HERE / 'PROTOCOL.md', Path(__file__))},
            'signals': records}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'forecasts.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Годовые прогнозы 2021 разошлись с квитанцией\n')
    else:
        print('12 прогнозов для счета 2021 совпали')


if __name__ == '__main__':
    main()
