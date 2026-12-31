"""Сопоставление прогнозов на одинаковых бумагах, без решения по долям"""

from math import fsum

import numpy as np

from r131 import feed
from r131.results.astra import api


LEVELS = (0.05, 0.50, 0.95)
COLUMNS = tuple(feed.LEVELS.index(q) for q in LEVELS)


def basket(matrix):
    """Арифметическое среднее по всем бумагам каждой совместной строки"""
    values = np.sort(matrix.mean(axis=1))
    return np.array([values.mean(), values[0], values[(len(values) - 1) // 20]])


def diagnose(job, h, b) -> dict:
    # В интерполяцию передаются исходные узлы, включая пересечения
    stats = np.stack([basket(feed.scenarios(job, nodes)) for nodes in (h, b)])
    if not np.isfinite(stats).all():
        raise ValueError("Неконечное изменение корзины")
    inversions = b[:, 1:] < b[:, :-1]
    clipped = np.maximum(np.sort(np.stack((h, b)), axis=2), -1.0)
    return dict(basket=stats, nodes=clipped[:, :, COLUMNS],
                crossed=int(inversions.any(axis=1).sum()), adjacent=int(inversions.sum()),
                clipped=int((b < -1).any(axis=1).sum()))


def freeze(school):
    """Все прогнозы фиксируются до создания итератора исходов"""
    forecasts, dates, errors = [], [], []
    attempts = 0
    for job, blocks in school:
        day = job["day"]
        if len(dates) >= len(feed.DAYS) or day != feed.DAYS[len(dates)]:
            raise ValueError("Календарь сигналов")
        record = dict(day=day, end=job["end"], size=job["size"], common=job["common"],
                      good=job["good"], rows=sum(len(b["y"]) for b in blocks),
                      status="INELIGIBLE", predicted=0, known=0, missing=0)
        dates.append(record)
        item = None
        if job["ready"]:
            attempts += 1
            if attempts > 235:
                raise ValueError("Превышен бюджет сигналов B")
            try:
                raw, splits, refused = api.fit(job, blocks)
                item = diagnose(job, feed.historical(job), raw)
                item.update(splits=splits, refused=refused)
                record.update(status="OK", predicted=len(job["keys"]))
            except ValueError:
                errors.append(dict(day=day, stage="FORECAST", reason="INVALID_INPUT_OR_FORECAST"))
                record["status"] = "STOP"
        # Только ключи для общего стыка с actual, без истории и моделей
        forecasts.append(({k: job[k] for k in ("day", "end", "keys")}, item))
    return forecasts, dates, errors


def measure(nodes, actual):
    """Суммы потерь и попаданий H и B на одной маске"""
    valid = np.array([x is not None for x in actual], dtype=bool)
    y = np.asarray([x for x in actual if x is not None], dtype=np.float64)
    if nodes.shape != (2, len(actual), len(LEVELS)) or not np.isfinite(nodes).all():
        raise ValueError("Узлы оценки")
    if not np.isfinite(y).all() or (y < -1).any():
        raise ValueError("Недопустимый исход")
    if not y.size:
        return None
    diff = y[None, :, None] - nodes[:, valid, :]
    loss = diff * (np.asarray(LEVELS) - (diff < 0))
    return np.stack((loss.sum(axis=1), (diff <= 0).sum(axis=1)))


def match(forecasts, dates, errors, outcomes):
    scores = []
    for (job, item), row, outcome in zip(forecasts, dates, outcomes, strict=True):
        if item is None:
            continue
        try:
            actual = feed.actual(job, outcome)
            result = measure(item["nodes"], actual)
        except (ValueError, KeyError, TypeError):
            errors.append(dict(day=job["day"], stage="OUTCOME", reason="INVALID_RESPONSE"))
            row["status"] = "STOP_EVALUATION"
            continue
        known = sum(x is not None for x in actual)
        row.update(known=known, missing=len(actual) - known)
        if result is None:
            row["status"] = "UNKNOWN"
        else:
            if known < len(actual):
                row["status"] = "PARTIAL"
            scores.append((job["end"][:4], known, result))
    return scores


def average(scores, monthly=True):
    """Сначала среднее внутри месяца или единое среднее по строкам"""
    if not scores:
        return None
    n = len(scores) if monthly else sum(size for _, size, _ in scores)
    values = [value / size if monthly else value for _, size, value in scores]
    # Суммирование по одной координате, без округления месячных метрик
    a = np.stack(values).reshape(len(scores), -1)
    return np.array([fsum(x) / n for x in a.T]).reshape(scores[0][2].shape)
