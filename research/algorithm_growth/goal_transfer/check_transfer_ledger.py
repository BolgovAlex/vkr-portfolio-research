"""Точный контроль MTM и moving blocks на искусственных трехмесячных путях."""

from fractions import Fraction as F
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
for candidate in (HERE, HERE.parent, HERE.parent / "transfer"):
    if (candidate / "transfer_experiment.py").is_file():
        sys.path.insert(0, str(candidate))
        break
else:
    raise RuntimeError("Рядом должен быть transfer_experiment.py")


def ledger_examples():
    import numpy as np

    from transfer_experiment import Game, ledger, macro_scenarios
    from goal_game import Outcome

    game = Game(1, 100, 10, 10, 0, 7, 0, 0, ((Outcome('x', 1, 0, 100),),))
    study = {'initial_real_usd': 100, 'monthly_real_contribution_usd': 10,
             'fee_per_side': .01, 'max_target_stock_usd': 60, 'goal_real_usd': 130, 'miss_budget': 2}

    def simulate(returns, blocked, **style):
        rows = [(np.array([0]), np.array([r]), np.array([denied])) for r, denied in zip(returns, blocked, strict=True)]
        return ledger(game, study, rows, True, **style)

    def check(book, **values):
        for key, value in values.items():
            assert abs(float(book[key][0]) - float(value)) < 1e-12, (key, book[key][0], value)

    # Первый заказ после отказа использует оба запланированных взноса в слой SPY
    buy = F(5500, 101)
    second = 60 - buy * F('1.1')
    cash_before_return = 65 - second * F('1.01')
    passive = simulate([0, .1, -.1], [True, False, False], passive_fraction=.5)
    check(passive, terminal=F('128.9'), exit=F('128.36'), shortfall=F('1.1'), misses=1,
          fees=(buy + second) / 100, reached=0,
          exposure=(buy / (55 + buy) + 60 / (60 + cash_before_return)) / 3,
          drawdown=1 - (54 + cash_before_return) / (buy * F('1.1') + 65))

    # Удержание без заявки не тратит бюджет, выросшая позиция остается сверх целевой квоты
    lookups = [np.full((1, 3, 7, 150), q, dtype=np.uint8) for q in (6, 6, 0)]
    active = simulate([.2, -.25, 0], [False, True, False], policy=lookups)
    check(active, terminal=F('122.86'), exit=F('122.86'), fees=F('1.14'), misses=0,
          exposure=(60 / F('99.4') + 72 / F('121.4')) / 3,
          drawdown=1 - F('103.4') / F('121.4') * F('112.86') / F('113.4'))
    blocked = simulate([.2, -.25, 0], [False, True, True], policy=lookups)
    check(blocked, terminal=F('123.4'), exit=F('122.86'), fees=F('.6'), misses=1,
          exposure=(60 / F('99.4') + 72 / F('121.4') + 54 / F('113.4')) / 3)

    # По последовательности искусственных меток наблюдается порядок блоков и лаг режима за стыком
    real = np.arange(72, dtype=float) / 100
    nominal = np.where(np.arange(72) % 2, -.05, .05)
    source = np.column_stack((real, nominal))
    same_masks = None
    for law, block in (('empirical_block_3', 3), ('empirical_block_6', 6)):
        paths = macro_scenarios(law, game, source, 12, 17, 893)
        regime, returns, masks = (np.stack(items) for items in zip(*paths))
        month = np.rint(returns * 100).astype(int)
        assert np.all(np.diff(month.reshape(12 // block, block, 17), axis=1) == 1)
        assert np.all(regime[0] == 0) and np.array_equal(regime[1:], month[:-1] % 2)
        assert masks.sum(axis=0).tolist() == [2] * 17
        if same_masks is not None:
            assert np.array_equal(same_masks, masks)
        same_masks = masks
    print('Точный контроль MTM, комиссии, кассы, пропусков, границ квоты и порядка блоков прошел')


if __name__ == "__main__":
    ledger_examples()
