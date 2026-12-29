"""Датированная выдача прогнозов и раскрытие парных исходов R89"""

from bisect import bisect_right
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
import json


KEY = ("year", "signal", "i", "j", "security_i", "security_j")
OUTCOME_FIELDS = (*KEY, "entry", "exit", "sessions", "y_i", "y_j", "status", "winner")
FORECAST_FIELDS = (*KEY, "h_wins", "h_ties", "h_numerator", "h_mean_gap",
                   "b_wins", "b_ties", "b_numerator", "b_mean_gap")
PAIRS = tuple(combinations(range(1, 17), 2))
PAIR_COUNT = len(PAIRS)
PROB_DEN = 120
SCORE_DEN = 2 * PROB_DEN ** 2
AFTER_CLOSE = "AFTER_CLOSE"
SCORE_FIELDS = ("known", "unknown", "h_square", "b_square", "h_correct", "b_correct")


class Refusal(Exception):
    def __init__(self, status, key, reason):
        self.status = status
        self.issue = {"key": key, "reason": reason}


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def iso(value, key):
    need(isinstance(value, str), key, "Ожидается дата ISO")
    try:
        result = date.fromisoformat(value)
    except ValueError as error:
        raise Refusal("STOP", key, "Неверная дата ISO") from error
    need(result.isoformat() == value, key, "Неверная дата ISO")
    return result


def fraction(value, key):
    need(isinstance(value, str) and bool(value), key, "Ожидается записанная дробь")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise Refusal("STOP", key, "Неверная дробь") from error


def natural(raw, key):
    need(isinstance(raw, str) and raw.isascii() and raw.isdecimal(), key, "Неверное целое значение")
    return int(raw)


@dataclass(frozen=True)
class Period:
    signal: str
    entry: str
    exit: str
    sessions: int | None


@dataclass(frozen=True)
class Plan:
    year: str
    trading: tuple[str, ...]
    periods: tuple[Period, ...]

    def version(self):
        raw = json.dumps(asdict(self), ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        return sha256(raw.encode("ascii")).hexdigest()


def build_plan(year, trading, signals):
    """Из известных торговых дат и сигналов получить сроки до чтения исходов"""
    trading, signals = tuple(trading), tuple(signals)
    need(trading == tuple(sorted(set(trading))) and signals == tuple(sorted(set(signals)))
         and signals and trading and signals[0] == trading[0] and set(signals) <= set(trading),
         year, "Нарушена последовательность календаря")
    entries = [bisect_right(trading, day) for day in signals]
    need(entries[-1] < len(trading), year, "Отсутствует первая сессия последнего окна")
    periods = tuple(Period(signal, trading[entries[i]], trading[entries[i + 1]],
                           entries[i + 1] - entries[i] + 1)
                    if i + 1 < len(signals) else Period(signal, "", "", None)
                    for i, signal in enumerate(signals))
    return Plan(year, trading, periods)


def verify_layout(entries, label):
    need(isinstance(entries, (tuple, list)) and len(entries) == PAIR_COUNT, label,
         "Неполная сетка 120 пар")
    roster = {}
    for pair, row in zip(PAIRS, entries, strict=True):
        need(isinstance(row, (tuple, list)) and len(row) == 6 and tuple(row[:2]) == pair
             and all(type(value) is int for value in row[:2]), label, "Пара пропущена, повторена или переставлена")
        i, j, code_i, code_j, h, b = row
        for ordinal, code in ((i, code_i), (j, code_j)):
            need(isinstance(code, str) and code and code == code.strip()
                 and roster.setdefault(ordinal, code) == code, label, "Код не согласован с порядковым номером")
        need(all(type(value) is int and 0 <= value <= PROB_DEN for value in (h, b)),
             label, "Числитель вероятности вне допустимой области")
    need(len(set(roster.values())) == 16, label, "Повтор выпуска в составе")
    return tuple(tuple(entry) for entry in entries)


def take_forecasts(year, signal, rows):
    label = f"{year}/{signal}/forecast"
    need(isinstance(rows, (tuple, list)) and len(rows) == PAIR_COUNT, label,
         "На сигнале требуются все 120 пар")
    result = []
    for row in rows:
        need(isinstance(row, dict) and row.keys() == set(FORECAST_FIELDS), label, "Неполная строка прогноза")
        need((row["year"], row["signal"]) == (year, signal), label, "Прогноз другого года или сигнала")
        key = f"{label}/{row['i']}/{row['j']}"
        numbers = []
        for model in ("h", "b"):
            wins, ties, numerator = (natural(row[f"{model}_{field}"], key)
                                     for field in ("wins", "ties", "numerator"))
            need(wins + ties <= 60 and numerator == 2 * wins + ties, key, "Числитель не соответствует 60 строкам")
            fraction(row[f"{model}_mean_gap"], key)
            numbers.append(numerator)
        result.append((natural(row["i"], key), natural(row["j"], key),
                       row["security_i"], row["security_j"], *numbers))
    return verify_layout(result, label)


def pair_score(numerator, winner):
    """Целые числители ошибки с общим знаменателем и удвоенная правильность"""
    loss_i, loss_j = (PROB_DEN - numerator) ** 2, numerator ** 2
    if winner == "TIE":
        return loss_i + loss_j, 1
    direction = "I" if numerator > PROB_DEN // 2 else "J" if numerator < PROB_DEN // 2 else "TIE"
    correct = 1 if direction == "TIE" else 2 * int(direction == winner)
    return 2 * (loss_i if winner == "I" else loss_j), correct


def close_period(year, period, forecasts, rows):
    label = f"{year}/{period.signal}/outcome"
    need(isinstance(rows, (tuple, list)) and len(rows) == PAIR_COUNT, label,
         "На сроке отсутствует часть пар")
    totals = dict.fromkeys(SCORE_FIELDS, 0)
    gaps, returns = [], {}
    for (i, j, code_i, code_j, h, b), row in zip(forecasts, rows, strict=True):
        expected = (year, period.signal, str(i), str(j), code_i, code_j)
        key = "/".join(expected)
        need(isinstance(row, dict) and row.keys() == set(OUTCOME_FIELDS), key, "Неполная строка исхода")
        need(tuple(row[field] for field in KEY) == expected, key, "Пропуск, повтор или чужой ключ исхода")
        need((row["entry"], row["exit"], row["sessions"]) == (period.entry, period.exit, str(period.sessions)),
             key, "Срок не соответствует заранее известному календарю")
        left, right = (fraction(row[field], key) if row[field] else None for field in ("y_i", "y_j"))
        for code, value in ((code_i, left), (code_j, right)):
            need((value is None or value >= -1) and returns.setdefault(code, value) == value,
                 key, "Реализация выпуска расходится между парами")
        if left is None or right is None:
            need(row["status"] == "UNKNOWN" and row["winner"] == "", key, "Неверный статус пропуска")
            totals["unknown"] += 1
            reason = "BOTH_UNKNOWN" if left is None and right is None else "I_UNKNOWN" if left is None else "J_UNKNOWN"
            gaps.append(dict(zip(KEY, (year, period.signal, i, j, code_i, code_j), strict=True)) |
                        dict(status="UNKNOWN", reason=reason, available_after=period.exit,
                             y_i=row["y_i"], y_j=row["y_j"]))
            continue
        winner = "I" if left > right else "J" if left < right else "TIE"
        need(row["status"] == "CONDITIONAL" and row["winner"] == winner, key, "Знак исхода не совпал с реализацией")
        totals["known"] += 1
        for model, numerator in (("h", h), ("b", b)):
            score, correct = pair_score(numerator, winner)
            totals[f"{model}_square"] += score
            totals[f"{model}_correct"] += correct
    return totals, gaps


def aggregate(scores):
    """Равные веса дат, а также равные веса пар и полные даты"""
    scores = list(scores)
    known = sum(row["known"] for row in scores)
    active = [row for row in scores if row["known"] > 0]
    complete = [row for row in active if row["known"] == PAIR_COUNT]
    result = dict(closed_dates=len(scores), evaluated_dates=len(active), full_dates=len(complete),
                  known=known, unknown=sum(row["unknown"] for row in scores))
    for model in ("h", "b"):
        for suffix, denominator, unit in (("square", SCORE_DEN, "brier"), ("correct", 2, "direction")):
            name = f"{model}_{suffix}"
            by_date = sum((Fraction(row[name], denominator * row["known"]) for row in active), Fraction())
            on_full = sum((Fraction(row[name], denominator * PAIR_COUNT) for row in complete), Fraction())
            result[f"{model}_{unit}"] = by_date / len(active) if active else None
            result[f"{model}_{unit}_pair"] = Fraction(sum(row[name] for row in active), denominator * known) if known else None
            result[f"{model}_{unit}_full"] = on_full / len(complete) if complete else None
            if unit == "brier":
                result[f"{model}_brier_date_sum"] = by_date if active else None
    for ending in ("", "_pair", "_full", "_date_sum"):
        h, b = (result[f"{m}_brier{ending}"] for m in ("h", "b"))
        result[f"delta{ending}"] = b - h if h is not None else None
    return result


def delta_sign(value):
    return "UNKNOWN" if value is None else "B" if value < 0 else "H" if value > 0 else "TIE"


class Evaluator:
    """Состояние одного года. Обратные вызовы запрашиваются после проверки фазы и даты"""

    def __init__(self, plan):
        self.plan = plan
        self.closed = 0
        self.pending = {}
        self.scores = {}
        self.by_signal = {period.signal: period for period in plan.periods}
        self.by_exit = {period.exit: period for period in plan.periods if period.exit}

    def snapshot(self):
        return dict(version=1, year=self.plan.year, schedule_sha256=self.plan.version(), closed=self.closed,
                    pending={signal: [list(row) for row in rows] for signal, rows in self.pending.items()},
                    scores=deepcopy(self.scores))

    @classmethod
    def restore(cls, plan, snapshot):
        label = f"{plan.year}/checkpoint"
        need(isinstance(snapshot, dict) and snapshot.keys() == {"version", "year", "schedule_sha256",
                                                                 "closed", "pending", "scores"}
             and type(snapshot["version"]) is int and snapshot["version"] == 1
             and snapshot["year"] == plan.year and snapshot["schedule_sha256"] == plan.version(),
             label, "Снимок относится к другому календарю или старту")
        closed = snapshot["closed"]
        need(type(closed) is int and 0 <= closed <= len(plan.trading), label, "Неверная граница снимка")
        day = plan.trading[closed - 1] if closed else ""
        pending, scores = snapshot["pending"], snapshot["scores"]
        need(isinstance(pending, dict) and isinstance(scores, dict)
             and pending.keys() == {period.signal for period in plan.periods if period.signal <= day < period.exit}
             and scores.keys() == {period.signal for period in plan.periods if period.exit and period.exit <= day},
             label, "Ожидающие и раскрытые сроки не соответствуют границе")
        restored = cls(plan)
        restored.closed = closed
        restored.pending = {signal: verify_layout(rows, label) for signal, rows in pending.items()}
        for signal, row in scores.items():
            need(isinstance(row, dict) and row.keys() == set(SCORE_FIELDS)
                 and all(type(value) is int and value >= 0 for value in row.values())
                 and row["known"] + row["unknown"] == PAIR_COUNT
                 and all(row[f"{model}_square"] <= SCORE_DEN * row["known"]
                         and row[f"{model}_correct"] <= 2 * row["known"] for model in ("h", "b")),
                 label, "Неверные счетчики раскрытого срока")
            restored.scores[signal] = dict(row)
        return restored

    def advance(self, day, phase, forecasts, outcomes):
        year = self.plan.year
        label = f"{year}/{day}"
        need(phase == AFTER_CLOSE, label, "Исходы доступны только после закрытия")
        need(self.closed < len(self.plan.trading) and day == self.plan.trading[self.closed],
             label, "Пропуск, повтор или чужая дата закрытия")
        due = self.by_exit.get(day)
        fresh = self.by_signal.get(day)
        gaps = []
        released_score = None
        new_forecast = None
        if due is not None:
            need(due.signal in self.pending, label, "Для срока нет принятого прогноза")
            released_score, gaps = close_period(year, due, self.pending[due.signal], outcomes(year, due.signal))
        if fresh is not None:
            new_forecast = take_forecasts(year, day, forecasts(year, day))
            if not fresh.exit:
                gaps.extend(dict(zip(KEY, (year, day, *row[:4]), strict=True)) |
                            dict(status="NO_HORIZON", reason="NO_FULL_EXIT", available_after="", y_i="", y_j="")
                            for row in new_forecast)
        if due is not None:
            self.scores[due.signal] = released_score
            self.pending.pop(due.signal)
        if fresh is not None and fresh.exit:
            self.pending[day] = new_forecast
        self.closed += 1
        stats = aggregate(self.scores.values())
        return dict(
            year=year, signal=day if fresh else "", date=day, released_signal=due.signal if due else "",
            issued_pairs=PAIR_COUNT * sum(period.signal <= day for period in self.plan.periods),
            pending_pairs=PAIR_COUNT * len(self.pending),
            evaluated_pairs=stats["known"], resolved_unknown=stats["unknown"],
            no_horizon=PAIR_COUNT * sum(not period.exit and period.signal <= day for period in self.plan.periods),
            **stats, sign=delta_sign(stats["delta"]), gaps=gaps,
        )
