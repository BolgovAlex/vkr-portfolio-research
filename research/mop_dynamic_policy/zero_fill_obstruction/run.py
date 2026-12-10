"""Verify the no-fill lower bound at every saved state of the moment guard."""

import argparse
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = HERE.parent / 'moment_guard_replay/result.json'
BASE_SHA = 'b5c1fd4351080cd703c69f4b0507a881003734d57658a36c2397c0b395a230b8'


def inspect(signals, moment_limit):
    states = {}
    for day, row in signals.items():
        scores = row['candidate_scores']
        hold = scores['hold']
        moment = Decimal(hold['K_t'])
        loss = Decimal(hold['upper_monthly_loss_probability'])
        if Decimal(hold['submitted_notional_usd']) != 0:
            raise ValueError(f'{day}: удержание содержит заявку')
        if any(Decimal(candidate['K_t']) < moment or Decimal(candidate['upper_monthly_loss_probability']) < loss
               for candidate in scores.values()):
            raise ValueError(f'{day}: пакет нарушает нижнюю границу нулевого исполнения')
        impossible = moment > moment_limit or loss > Decimal('0.05')
        if impossible != row['no_joint_package'] or impossible != row['fallback_used']:
            raise ValueError(f'{day}: резервное правило расходится с результатом для удержания')
        states[day] = {'K_hold': str(moment), 'loss_upper_hold': str(loss), 'locally_impossible': impossible}
    return {'states': states, 'no_feasible_package': sum(item['locally_impossible'] for item in states.values())}


def calculate():
    payload = BASE.read_bytes()
    if sha256(payload).hexdigest() != BASE_SHA:
        raise ValueError('Изменился принятый годовой повтор')
    baseline = json.loads(payload)
    moment_limit = Decimal(baseline['setup']['g'])
    states = {key: inspect(value['signals'], moment_limit) for key, value in baseline['guard']['moments'].items()}
    states['2021'] = inspect(baseline['calendar_2021']['books']['guard']['moment_signals'], moment_limit)
    if [group['no_feasible_package'] for group in states.values()] != [6, 6, 6, 0]:
        raise ValueError('Число недопустимых состояний изменилось')
    return {'base_sha256': BASE_SHA, 'moment_limit': str(moment_limit), 'by_calendar': states}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    result = json.dumps(calculate(), indent=2, ensure_ascii=False) + '\n'
    if not parser.parse_args().check:
        print(result, end='')
    elif result != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Состояния нулевого исполнения разошлись с квитанцией\n')
    else:
        print('Нижние границы нулевого исполнения совпали в 48 состояниях')


if __name__ == '__main__':
    main()
