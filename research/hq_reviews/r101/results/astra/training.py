"""Ключи признаков на сигнале и доступные к отсечке прошлые примеры S03"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import cached_property
from hashlib import sha256

MASKS = {"price7": ("price7",), "market4": ("price2", "bars2"),
         "full5": ("price2", "bars2", "cfo")}
OBSERVED = {"observed_archive_proxy", "observed_saved_snapshot_proxy"}
Key = tuple[str, str]


def utc(value):
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Отсечка без часового пояса")
    return dt.astimezone(timezone.utc)


def shift(month, delta):
    y, m = map(int, month.split("-"))
    yy, mm = divmod(y*12+m-1+delta, 12)
    return f"{yy:04d}-{mm+1:02d}"


def block(month):
    return tuple(shift(month, i) for i in range(-61, -1))


def checksum(keys):
    return sha256("".join(d+"\t"+k+"\n" for d, k in keys).encode("utf-8")).hexdigest()


def key(row):
    return row["signal_date"], row["security_id"]


def unique(rows, get):
    result = {}
    for r in rows:
        k = get(r)
        if k in result:
            raise ValueError(f"Дубликат ключа {k}")
        result[k] = r
    return result


def eligible(row, mask):
    flags = [row.get(k, "") for k in MASKS[mask]]
    if any(v not in ("0", "1", "") for v in flags):
        raise ValueError("Флаг признака вне 0, 1 или пустого поля")
    if "0" in flags:
        return False
    return None if "" in flags else True


@dataclass(frozen=True)
class Selection:
    month: str
    cutoff: datetime
    mask: str
    current: tuple[Key, ...] | None
    history: dict[str, tuple[Key, ...]]
    incomplete: tuple[str, ...]
    reason: str

    @cached_property
    def keys(self):
        return tuple(k for group in self.history.values() for k in group)

    @cached_property
    def sha256(self):
        return checksum(self.keys)

    @cached_property
    def current_sha256(self):
        return checksum(self.current) if self.current is not None else None


class TrainingIndex:
    """Отбор на переданных строках. Входы после создания индекса не изменять"""

    def __init__(self, cohorts, signals, feedback):
        self.cohorts = unique(cohorts, lambda r: r["signal_date"][:7])
        self.months = sorted(self.cohorts)
        self.signals = unique(signals, key)
        self.feedback = unique(feedback, key)
        self.dates = defaultdict(list)
        for k in sorted(self.signals):
            self.dates[k[0]].append(k)
        self._candidates = {}
        self._completed = {}

    def time(self, month):
        row = self.cohorts.get(month)
        return utc(row["signal_at_utc"]) if row and row.get("signal_at_utc") else None

    def _features(self, month, mask):
        tag = month, mask
        if tag not in self._candidates:
            row = self.cohorts[month]
            keys = self.dates[row["signal_date"]]
            valid = []
            if not row.get("original_admitted") or not row.get("quarantined_admissions"):
                reason = "MISSING_COUNT"
            else:
                expected = int(row["original_admitted"])-int(row["quarantined_admissions"])
                reason = "" if len(keys) == expected else "MISSING_KEYS"
            for k in keys:
                available = eligible(self.signals[k], mask)
                if available is None:
                    reason = "MISSING_FLAG"
                elif available:
                    valid.append(k)
            self._candidates[tag] = tuple(valid), reason
        return self._candidates[tag]

    def _past(self, month, mask, cutoff):
        # Кеш только для целиком раскрытых групп, без переноса назад на раннюю дату
        tag = month, mask
        saved = self._completed.get(tag)
        if saved and saved[0] <= cutoff:
            return saved[1]
        keys, reason = self._features(month, mask)
        completed = []
        unresolved = bool(reason)
        can_cache = True
        for k in keys:
            label = self.feedback.get(k)
            if label is None:
                unresolved = True
                continue
            stamp = label.get("available_at_utc")
            if not stamp:
                if label.get("status") in OBSERVED or not label.get("status"):
                    unresolved = True
                continue
            when = utc(stamp)
            if when >= cutoff:
                unresolved = True
                can_cache = False
                continue
            if label.get("status") not in OBSERVED:
                continue
            end = label.get("label_end_date")
            if not end or not date.fromisoformat(k[0]) < date.fromisoformat(end) <= when.date():
                unresolved = True
                continue
            completed.append(k)
        result = tuple(completed), unresolved
        if can_cache:
            self._completed[tag] = cutoff, result
        return result

    def select(self, cutoff, mask, *, month=None):
        """Отсечка с часовым поясом, по умолчанию сигнал ее месяца UTC"""
        if mask not in MASKS:
            raise ValueError("Неизвестная маска")
        at = utc(cutoff)
        month = month or at.strftime("%Y-%m")
        when = self.time(month)
        current, reason = None, "NO_COHORT" if when is None else "NOT_RELEASED"
        if when is not None and when <= at:
            keys, reason = self._features(month, mask)
            if not reason:
                current = keys

        history, incomplete = {}, []
        for prior in self.months:
            if prior >= month:
                break
            earlier = self.time(prior)
            if earlier is None or earlier > at:
                incomplete.append(prior)
                continue
            records, partial = self._past(prior, mask, at)
            history[prior] = records
            if partial:
                incomplete.append(prior)
        return Selection(month, at, mask, current, history, tuple(incomplete), reason)


def decision(sample: Selection):
    """Проверка 60 месяцев и дополнительная оценка общих ключей без изменения отбора"""
    months = block(sample.month)
    current = sample.current
    groups = sample.history
    missing = [m for m in months if m not in groups or m in sample.incomplete]
    thin = [m for m in months if m not in missing and len(groups[m]) < 16]
    qualified = [m for m, g in groups.items() if len(g) >= 16]
    same_lag = sum(m <= months[-1] for m in qualified)

    def check(fail, unknown):
        if (current is not None and len(current) < 16) or fail:
            return "FAIL"
        if current is None or unknown:
            return "UNKNOWN"
        return "PASS"

    status = check(bool(thin), bool(missing))
    common = None
    if current is not None and not missing:
        shared = {k for d, k in current}
        for m in months:
            shared.intersection_update(k for d, k in groups[m])
        common = len(shared)
    first_gap = min(missing+thin, default="")

    def any_months(n):
        partial = bool(sample.incomplete)
        return check(n < 60 and not partial, n < 60 and partial)

    return dict(status=status, good_dates=len(qualified), any60=any_months(len(qualified)),
                any60_lag2=any_months(same_lag), block_missing=len(missing), block_thin=len(thin),
                first_gap=first_gap, missing_dates="|".join(missing), thin_dates="|".join(thin),
                first_gap_examples=len(groups[first_gap]) if first_gap in thin else None,
                common=common)
