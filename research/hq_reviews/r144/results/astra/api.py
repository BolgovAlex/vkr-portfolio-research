"""Сравнение прогнозов чистого разрыва B минус H на одной панели"""

from math import fsum

import numpy as np

from r143.results.sol_1.api import block_indices, bounds


_BP = 10_000
_MODELS = ("mix", "H", "B", "fee")


def _mean(values):
    return fsum(values) / len(values)


def _panel(rows):
    if not rows:
        raise ValueError("Нет месячных переходов")
    d = np.array([r["d"] for r in rows], dtype=float)
    errors = {k: (np.array([r["pred"][k] for r in rows], dtype=float) - d) * _BP
              for k in _MODELS}
    if not all(np.isfinite(v).all() for v in errors.values()):
        raise ValueError("Неизвестный прогноз или исход")
    choice = [r["choice"]["mix"] for r in rows]
    if any(c not in ("H", "B") for c in choice):
        raise ValueError("Неизвестное действие смеси")
    # Берем сохраненный выбор до исхода, без округления или повторного выбора
    d *= _BP
    loss = np.maximum(0.0, np.where(np.array(choice) == "B", -d, d))
    return errors, {k: v ** 2 for k, v in errors.items()}, loss


def _primary(squares, loss, interval):
    result = {"mse_" + k: _mean(v) / _BP**2 for k, v in squares.items()}
    low, high = interval
    result.update(low=low / _BP**2, high=high / _BP**2, regret=_mean(loss) / _BP)
    return result


def forecast(rows):
    """MSE и парный интервал в квадратах натурального логарифма, потеря в логарифмах"""
    _, squares, loss = _panel(rows)
    interval, _ = bounds(squares["mix"] - squares["H"], block_indices(len(rows), 6))
    return _primary(squares, loss, interval)
