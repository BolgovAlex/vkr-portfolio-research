"""Пул Марковица из датированного снимка и созревших прошлых меток"""

from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from archive import Archive, Label, to_month


LOOKBACKS = (12, 24, 36, 60)
ISSUES = 16
MIN_EQUITY_ISSUES = 8
ISSUE_CAP = Fraction(1, 10)
EQUITY_TARGET = Fraction(4, 5)
PRICE_WARMUP_SESSIONS = 253
OBSERVED = frozenset(("observed_archive_proxy", "observed_saved_snapshot_proxy"))


@dataclass(frozen=True, slots=True)
class Member:
    security: str
    known_months: int
    gap_month: int
    gap_reason: str

    def eligible(self, lookback):
        return self.known_months >= lookback


@dataclass(frozen=True, slots=True)
class Pool:
    month: int
    history_end: int
    status: str
    cause: str | None
    current_price7_unknown: int | None
    members: tuple[Member, ...]

    def keys(self, lookback):
        if lookback not in LOOKBACKS:
            raise ValueError(f"Длина истории вне контракта {lookback}")
        if self.status == "UNKNOWN":
            return None
        return frozenset(member.security for member in self.members if member.eligible(lookback))


def matured(label: Label | None, past_date, cutoff: datetime):
    if label is None or label.available_at is None or label.available_at >= cutoff:
        return False
    return (
        label.status in OBSERVED
        and label.end_date is not None
        and to_month(label.end_date) == to_month(past_date) + 1
        and label.end_date <= label.available_at.date()
    )


def consecutive_history(archive, history_end, security, cutoff):
    """Начинаем с t-2 и останавливаемся при первом пробеле"""
    month = history_end
    while True:
        cohort = archive.cohorts.get(month)
        previous = archive.features.get(month)
        if cohort is None or previous is None:
            reason = "NO_DATED_HISTORY"
        elif cohort.cutoff is None or cohort.cutoff >= cutoff:
            reason = "HISTORY_SNAPSHOT_TIME_UNKNOWN"
        elif security not in previous:
            reason = "HISTORICAL_KEY_ABSENT"
        elif previous[security] is not True:
            reason = "HISTORICAL_PRICE7_UNCONFIRMED"
        elif not matured(archive.labels.get(month, {}).get(security), cohort.signal_date, cutoff):
            reason = "NO_MATURE_LABEL_AS_OF"
        else:
            month -= 1
            continue
        return Member(security, history_end - month, month, reason)


def pool_at(archive: Archive, month: int) -> Pool:
    """Создает список ключей для месяца сигнала без его меток и без следующего снимка"""
    history_end = month - 2
    cohort = archive.cohorts.get(month)
    current = archive.features.get(month)
    if cohort is None or current is None:
        return Pool(month, history_end, "UNKNOWN", "NO_DATED_SIGNAL", None, ())
    if cohort.cutoff is None:
        return Pool(month, history_end, "UNKNOWN", "SIGNAL_CUTOFF_UNKNOWN", None, ())

    omitted = max(0, cohort.included - len(current)) if cohort.included is not None else 0
    unknown = omitted + sum(flag is None for flag in current.values())
    candidates = tuple(
        consecutive_history(archive, history_end, security, cohort.cutoff)
        for security in sorted(current) if current[security] is True
    )
    return Pool(month, history_end, "PARTIAL" if unknown else "OK",
                "CURRENT_FEATURES_INCOMPLETE" if unknown else None, unknown, candidates)


def rank_cap(observations, width=ISSUES):
    return min(width, max(0, observations - 1))


def equity_cap(width):
    return min(Fraction(1), width * ISSUE_CAP)


def required_replacements(overlap, width=ISSUES):
    """Достижимая парная нижняя граница при двух пулах достаточной ширины"""
    return max(0, width - overlap)
