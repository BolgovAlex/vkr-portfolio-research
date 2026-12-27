"""Статическая сверка ценовых фаз R74 по датированным срезам."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date

from adapter import process


PHASES = ("signal", "close", "execution")
REGIMES = ("source", "0", "1", "2")
KEY_FIELDS = ("phase", "signal", "date", "security_id")
PriceKey = tuple[str, str, str, str]
PriceRow = dict[str, str]


def _key(row):
    return row["phase"], row["signal"], row["date"], row["security_id"]


def _index(rows, key, label):
    index = {}
    for row in rows:
        identity = key(row)
        if identity in index:
            raise ValueError(f"{label}: повтор ключа {identity}")
        index[identity] = row
    return index


def _iso_day(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"Дата вне формата YYYY-MM-DD: {value}")
    return value


def _calendar(layout):
    windows = _index(layout["windows"], lambda row: _iso_day(row["signal"]), "windows")
    if not windows:
        raise ValueError("Пустая сетка окон")
    by_day = _index(layout["sessions"], lambda row: _iso_day(row["date"]), "sessions")
    sessions = defaultdict(list)
    for day, row in by_day.items():
        signal = row["signal"]
        if signal not in windows or day <= signal:
            raise ValueError(f"Сессия {day} вне окна {signal}")
        sessions[signal].append(day)
    previous_end = None
    for signal, window in sorted(windows.items()):
        days = sorted(sessions[signal])
        if (
            not days
            or days[0] != window["execution"]
            or days[-1] != window["end"]
            or len(days) != int(window["sessions"])
            or (previous_end is not None and signal != previous_end)
        ):
            raise ValueError(f"Не совпадают границы или сессии окна {signal}")
        previous_end = window["end"]
    dates = sorted(windows.keys() | by_day.keys())
    return dates, windows, {day: row["signal"] for day, row in by_day.items()}


def _expected_prices(layout, windows, session_signal):
    expected = {}

    def put(key, status):
        if key in expected or status not in ("OK", "UNKNOWN", "SCENARIO_ONLY"):
            raise ValueError(f"Повтор или недопустимый статус {key}: {status}")
        expected[key] = status

    for row in layout["marks"]:
        signal = row["signal"]
        if signal not in windows or row["next_session"] != windows[signal]["execution"]:
            raise ValueError(f"Отметка вне сигнала: {signal}")
        flag = row["nominal_mark_admitted"]
        if flag not in ("0", "1"):
            raise ValueError(f"Неизвестный допуск отметки: {flag}")
        put(("signal", signal, signal, row["security_id"]), "OK" if flag == "1" else "UNKNOWN")

    for phase, table in (("close", "closes"), ("execution", "execution")):
        for row in layout[table]:
            signal, day = row["signal"], row["date"]
            if session_signal.get(day) != signal or (phase == "execution" and day != windows[signal]["execution"]):
                raise ValueError(f"Строка {phase} вне своей сессии: {signal}/{day}")
            status = row["admissible"]
            if status not in ("OK", "UNKNOWN"):
                raise ValueError(f"Неизвестный допуск {phase}: {status}")
            put((phase, signal, day, row["security_id"]), status)

    for row in layout["conditional"]:
        signal, day, issue = row["signal"], row["date"], row["security_id"]
        if (
            session_signal.get(day) != signal
            or day == windows[signal]["execution"]
            or expected.get(("close", signal, day, issue)) != "UNKNOWN"
            or row["scenario"] != "PLAN_CLOSE_3"
            or _iso_day(row["scheduled"]) < day
        ):
            raise ValueError(f"Условная проекция не соответствует ключу {signal}/{day}/{issue}")
        put(("conditional_close", signal, day, issue), "SCENARIO_ONLY")
    return expected


def _stopped(reason):
    return {"status": "STOP", "reason": reason}


@dataclass(frozen=True)
class ProjectionFrame:
    """Цена, множитель и ожидаемый статус передаются как раздельные описи."""

    prices: dict[PriceKey, PriceRow]
    scales: dict[tuple[str, str], str]
    expected: dict[PriceKey, str]
    through: str | None = None

    def prefix(self, day):
        if self.through is not None and day > self.through:
            raise ValueError("Нельзя расширить физически обрезанный срез")
        return ProjectionFrame(
            {key: row.copy() for key, row in self.prices.items() if key[2] <= day},
            {key: scale for key, scale in self.scales.items() if key[0] <= day},
            {key: status for key, status in self.expected.items() if key[2] <= day},
            day,
        )

    def select(self, key: PriceKey, regime: str):
        phase, _, day, _ = key
        if self.through is not None and day > self.through:
            return _stopped("DATE_AFTER_PREFIX")
        if regime not in REGIMES or phase not in (*PHASES, "conditional_close"):
            return _stopped("UNKNOWN_PHASE_OR_REGIME")
        if key not in self.expected:
            return _stopped("KEY_OUTSIDE_LAYOUT")
        row = self.prices.get(key)
        scale = "1" if regime == "source" else self.scales.get((day, regime))
        if row is None or scale is None:
            return {"status": "UNKNOWN", "reason": "PINNED_PROJECTION_MISSING"}
        if row["status"] != self.expected[key]:
            return _stopped("AVAILABILITY_CONFLICT")
        nominal = None
        if row["status"] == "OK":
            try:
                nominal = int(row["source_cents"])
            except ValueError:
                return _stopped("INVALID_PINNED_NOMINAL")
        return process({
            "op": "project",
            **dict(zip(KEY_FIELDS, key, strict=True)),
            "regime": regime,
            "scale": scale,
            "nominal_cents": nominal,
            "row": row.copy(),
        })


def _phase_overlaps(frame, replies):
    overlaps = {}
    for left, right, label in (
        ("signal", "close", "signal_close"),
        ("execution", "close", "execution_close"),
    ):
        sides = {
            phase: {(day, issue): (phase, signal, day, issue)
                    for row_phase, signal, day, issue in frame.expected if row_phase == phase}
            for phase in (left, right)
        }
        # Каждая физическая дата закрытия принадлежит ровно одному окну
        shared = sides[left].keys() & sides[right].keys()
        if left == "execution" and len(shared) != len(sides[left]):
            raise ValueError("Цена фазы исполнения отсутствует в фазе закрытия")
        counts = Counter()
        for physical_key in sorted(shared):
            left_key, right_key = (sides[phase][physical_key] for phase in (left, right))
            for regime in REGIMES:
                a, b = replies[left_key, regime], replies[right_key, regime]
                if (a["status"], a.get("cents")) != (b["status"], b.get("cents")):
                    raise ValueError(f"Расходятся цены на стыке фаз {physical_key}, режим {regime}")
            counts[replies[left_key, "source"]["status"]] += 1
        overlaps[f"{label}_shared"] = len(shared)
        overlaps[f"{label}_known"] = counts["OK"]
        overlaps[f"{label}_unknown"] = counts["UNKNOWN"]
    return overlaps


def calendar_projection(price_rows, scale_rows, layout):
    """Сверяет выбор каждой даты после независимой физической обрезки источников."""
    dates, windows, session_signal = _calendar(layout)
    expected = _expected_prices(layout, windows, session_signal)
    prices = _index(price_rows, _key, "prices")
    levels = _index(scale_rows, lambda row: (row["date"], row["regime"]), "scale")
    if prices.keys() != expected.keys():
        raise ValueError("Ключи ценовых проекций расходятся с описью фаз")
    if levels.keys() != {(day, regime) for day in dates for regime in REGIMES if regime != "source"}:
        raise ValueError("Ключи множителей расходятся с календарем режимов")
    frame = ProjectionFrame(prices, {key: row["scale"] for key, row in levels.items()}, expected)
    keys_by_day = defaultdict(list)
    for key in sorted(expected):
        keys_by_day[key[2]].append(key)

    full_replies = {}
    coverage, prefixes, unknown, conditional = [], [], [], []
    counts = Counter()
    equal_by_regime = dict.fromkeys(REGIMES, 0)
    different_by_regime = dict.fromkeys(REGIMES, 0)
    for day in dates:
        prefix = frame.prefix(day)
        groups = defaultdict(Counter)
        for key in keys_by_day[day]:
            phase, signal, _, issue = key
            expected_status = "STOP" if phase == "conditional_close" else expected[key]
            for regime in REGIMES:
                full, cut = frame.select(key, regime), prefix.select(key, regime)
                if full != cut or full["status"] != expected_status:
                    raise ValueError(f"Расходится выбор цены {key}, режим {regime}: {full}, {cut}")
                full_replies[key, regime] = full
                counts[expected_status] += 1
                if phase == "conditional_close":
                    normal = prefix.select(("close", signal, day, issue), regime)
                    if normal["status"] != "UNKNOWN":
                        raise ValueError(f"Условная цена заполнила исходный пропуск {key}, режим {regime}")
                    conditional.append({
                        "signal": signal, "date": day, "security_id": issue, "regime": regime,
                        "ordinary_status": normal["status"], "conditional_status": cut["status"],
                        "conditional_reason": cut["reason"],
                    })
                    continue
                group = groups[phase, signal, regime]
                group[expected_status] += 1
                if expected_status == "UNKNOWN" and regime == "source":
                    unknown.append({
                        "signal": signal, "date": day, "phase": phase, "security_id": issue,
                        "regimes_checked": len(REGIMES), "status": "UNKNOWN", "reason": cut["reason"],
                    })
                if expected_status == "OK":
                    equal = cut["nominal_cents"] == cut["cents"]
                    group["EQUAL" if equal else "DIFFERENT"] += 1
                    if equal:
                        equal_by_regime[regime] += 1
                    else:
                        different_by_regime[regime] += 1
        for (phase, signal, regime), group in sorted(groups.items()):
            coverage.append({
                "signal": signal, "date": day, "phase": phase, "regime": regime,
                "expected": group["OK"] + group["UNKNOWN"],
                "known": group["OK"], "unknown": group["UNKNOWN"],
                "equal_to_nominal": group["EQUAL"], "different_from_nominal": group["DIFFERENT"],
                "prefix_matches": group["OK"] + group["UNKNOWN"],
            })
        prefixes.append({
            "date": day, "expected_prefix_rows": len(prefix.expected),
            "price_prefix_rows": len(prefix.prices), "scale_prefix_rows": len(prefix.scales),
            "selected_keys_today": len(keys_by_day[day]),
            "ordinary_matches": sum(group["OK"] + group["UNKNOWN"] for group in groups.values()),
            "conditional_stops": sum(expected[key] == "SCENARIO_ONLY" for key in keys_by_day[day]) * len(REGIMES),
        })

    return {
        "summary": {
            "dates": len(dates), "signals": len(windows), "following_sessions": len(session_signal),
            "ordinary_rows": sum(status != "SCENARIO_ONLY" for status in expected.values()),
            "ordinary_checks": counts["OK"] + counts["UNKNOWN"],
            "known_checks": counts["OK"], "unknown_checks": counts["UNKNOWN"],
            "prefix_matches": counts["OK"] + counts["UNKNOWN"],
            "conditional_stops": counts["STOP"],
            "equal_to_nominal_by_regime": equal_by_regime,
            "different_from_nominal_by_regime": different_by_regime,
            **_phase_overlaps(frame, full_replies),
        },
        "rows": {
            "coverage.csv": coverage,
            "projection_prefixes.csv": prefixes,
            "projection_unknown.csv": unknown,
            "conditional_exclusion.csv": conditional,
        },
    }
