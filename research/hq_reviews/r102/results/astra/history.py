"""Входы на одной сессии, последующее наблюдение и отсечка истории R102"""

from dataclasses import dataclass
from datetime import date
from functools import cache
from typing import NamedTuple

FEATURES = ("mom21", "mom252", "vol63")
LEVELS = ("1", "2", "3", "4", "5", "EMPTY")
MINIMUM = 16


class Stop(ValueError):
    """Нарушена однозначность ключа или времени"""


@cache
def shift(month, offset):
    y, m = map(int, month.split("-"))
    y, m = divmod(y * 12 + m - 1 + offset, 12)
    return f"{y:04d}-{m + 1:02d}"


def flag(value):
    if value not in ("0", "1"):
        raise Stop("Не задан двоичный статус")
    return value == "1"


class Key(NamedTuple):
    signal: str
    series: str
    spell: str


@dataclass(frozen=True, slots=True)
class Snapshot:
    signal: str
    groups: dict[str, tuple[str, ...]]
    p: tuple[Key, ...]


def snapshot(signal, rows):
    """Фиксируем состав, три номера групп и P до доступа к проверке правой границы"""
    date.fromisoformat(signal)
    groups, keys = {}, []
    for row in rows:
        series, spell = row["series"], row["spell"]
        if row["signal"] != signal or not series or not spell or series in groups:
            raise Stop(f"Неоднозначный срез {signal}")
        history = int(row["history_adj"])
        if not 0 <= history <= 253:
            raise Stop("Длина истории вне диапазона")
        conflict = flag(row["conflict"])
        cells = tuple(row[f + "_group"] or "EMPTY" for f in FEATURES)
        if any(c not in LEVELS for c in cells):
            raise Stop("Неизвестный номер группы")
        if any(c != "EMPTY" and (conflict or history < n)
               for c, n in zip(cells, (22, 253, 64))):
            raise Stop("Номер группы без необходимой истории")
        groups[series] = cells
        if not conflict and history == 253:
            keys.append(Key(signal, series, spell))
    return Snapshot(signal, groups, tuple(sorted(keys)))


class Check(NamedTuple):
    close_next: bool
    close_end: bool
    adj_end: bool
    member_end: bool
    same_source_end: bool


def join_after(snap, month_end, rows):
    """Проверка отдельной таблицы после фиксации среза, без отбора по исходу"""
    if date.fromisoformat(month_end).isoformat()[:7] != shift(snap.signal[:7], 1):
        raise Stop("Не следующий месяц")
    after = {}
    session = None
    for row in rows:
        series = row["series"]
        if (row["signal"] != snap.signal or series not in snap.groups or series in after
                or row["month_end"] != month_end):
            raise Stop(f"Неоднозначное соединение на {snap.signal}")
        if session is None:
            session = date.fromisoformat(row["next_session"]).isoformat()
        if not snap.signal < session <= month_end or session != row["next_session"]:
            raise Stop("Нарушен календарь наблюдения")
        item = Check(*(flag(row[field]) for field in Check._fields))
        if item.adj_end and not item.close_end:
            raise Stop("Скорректированный конец без закрытия")
        after[series] = item
    if after.keys() != snap.groups.keys():
        raise Stop(f"Неполная проверка среза {snap.signal}")
    return after


@dataclass(frozen=True, slots=True)
class Examples:
    end: str
    basic: tuple[Key, ...]
    retained: tuple[Key, ...]
    strict: tuple[Key, ...]


def completed(snap, end, rows, *, cutoff):
    """Раньше следующего дня после конца месяца метки не читаются"""
    if date.fromisoformat(end) >= date.fromisoformat(cutoff):
        return None
    after = join_after(snap, end, rows)
    basic = tuple(k for k in snap.p if after[k.series].adj_end)
    retained = tuple(k for k in basic if after[k.series].member_end)
    strict = tuple(k for k in retained if after[k.series].same_source_end)
    return Examples(end, basic, retained, strict)


class Window(NamedTuple):
    current: tuple[Key, ...]
    past: dict[str, tuple[Key, ...] | None]

    @property
    def ready(self):
        return len(self.past) == 60 and len(self.current) >= MINIMUM and all(
            keys is not None and len(keys) >= MINIMUM for keys in self.past.values()
        )

    def common(self):
        """Отдельная проверка H60 на непрерывном составе, вызывается для retained/strict"""
        if len(self.past) != 60:
            return None
        ids = {(k.series, k.spell) for k in self.current}
        for keys in self.past.values():
            if keys is None:
                return None
            ids.intersection_update((k.series, k.spell) for k in keys)
        return len(ids)


class History:
    """Срезы и строки проверок индексируются месяцем исходного сигнала"""

    def __init__(self, snapshots, ends, outcomes):
        self.snapshots = snapshots
        self.ends = ends
        self.outcomes = outcomes
        self._closed = {}

    def examples(self, month, *, cutoff):
        cutoff = date.fromisoformat(cutoff).isoformat()
        end = self.ends.get(shift(month, 1))
        if end is None or end >= cutoff or month not in self.snapshots:
            return None
        if month not in self._closed:
            snap = self.snapshots[month]
            if snap.signal[:7] != month:
                raise Stop("Срез относится к другому месяцу")
            if month not in self.outcomes:
                return None
            self._closed[month] = completed(snap, end, self.outcomes[month], cutoff=cutoff)
        return self._closed[month]

    def window(self, signal, mode="basic", *, first=None):
        """Ровно 60 календарных месяцев, None сохраняет неподтвержденный месяц"""
        date.fromisoformat(signal)
        current = self.snapshots[signal[:7]]
        if current.signal != signal or mode not in ("basic", "strict", "retained"):
            raise Stop("Неверная сессия или режим")
        past = {}
        for offset in range(-61, -1):
            month = shift(signal[:7], offset)
            block = None if first and month < first else self.examples(month, cutoff=signal)
            past[month] = None if block is None else getattr(block, mode)
        return Window(current.p, past)
