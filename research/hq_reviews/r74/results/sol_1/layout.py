"""Статическая сверка состава, статусов отметок и закрытого календаря"""

from collections import defaultdict
from itertools import product

from adapter import MODELS, signal_date


START, PREFIX_END, END = "2019-12-31", "2020-02-03", "2020-12-30"
PRICE_FIELDS = ("source_cents", "m0_cents", "m1_cents", "m2_cents")


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Issue(status, key, reason)


def keyed(rows, columns, label):
    index = {}
    for row in rows:
        key = tuple(row.get(field) for field in columns)
        require(all(key) and key not in index, label, f"пустой или повторный ключ {key}")
        index[key] = row
    return index


def natural(value, key):
    require(isinstance(value, str) and value.isascii() and value.isdecimal(), key, "ожидается неотрицательное целое")
    return int(value)


def windows_by_signal(windows, sessions):
    indexed = keyed(windows, ("signal",), "windows")
    grouped = defaultdict(list)
    for (signal, day) in keyed(sessions, ("signal", "date"), "sessions"):
        require((signal,) in indexed and signal_date(day), f"sessions/{signal}/{day}", "неверный ключ календаря")
        grouped[signal].append(day)
    ordered = {}
    all_dates = [START]
    for (signal,), row in sorted(indexed.items()):
        days = sorted(grouped[signal])
        key = f"windows/{signal}"
        require(days and len(days) == natural(row["sessions"], key), key, "нет полного календаря", "UNKNOWN")
        require(signal == all_dates[-1] and signal < days[0] and (days[0], days[-1]) == (row["execution"], row["end"]),
                key, "не согласуются стык, следующее закрытие и конец окна")
        ordered[signal] = days
        all_dates.extend(days)
    require(len(ordered) == 12 and len(all_dates) == len(set(all_dates)) == 253 and all_dates[-1] == END,
            "sessions", "нет общей сетки из 252 переходов", "UNKNOWN")
    return ordered


def inspect_marks(windows, universe, marks, prices):
    all_keys = keyed(universe, ("signal", "security_id"), "universe")
    marks_by_key = keyed(marks, ("signal", "security_id"), "marks")
    quotes = keyed(prices, ("signal", "security_id"), "prices")
    require(len(all_keys) == 490 and all_keys.keys() == marks_by_key.keys() == quotes.keys(),
            "signal_keys", "ключи состава, отметок и проекции расходятся", "UNKNOWN")
    grouped = defaultdict(dict)
    for (signal, sid), row in all_keys.items():
        key = f"{signal}/{sid}"
        mark = marks_by_key[signal, sid]
        quote = quotes[signal, sid]
        require(signal in windows and row["active"] in ("0", "1")
                and (row["active"], row["ordinal"]) == (mark["active"], mark["ordinal"]),
                key, "порядок или состав расходится")
        require(mark["next_session"] == windows[signal][0] and quote["date"] == signal and quote["phase"] == "signal",
                key, "отметка относится к другой дате или фазе")
        limit = mark["nominal_mark_admitted"]
        require(limit in ("0", "1") and quote["status"] == ("OK" if limit == "1" else "UNKNOWN")
                and mark["strict_status"] in ("OK", "UNKNOWN", "STOP"), key, "статус отметки расходится с проекцией")
        if limit == "1":
            require(mark["admission"] == "CONDITIONAL" and mark["mark_status"] == "conditional_nominal_close"
                    and all(natural(quote[field], f"{key}/{field}") > 0 for field in PRICE_FIELDS),
                    key, "условная отметка не согласована или неположительна")
        else:
            require(mark["admission"] == "UNKNOWN" and all(quote[field] == "" for field in PRICE_FIELDS),
                    key, "значения переданы при UNKNOWN")
        grouped[signal][sid] = row
    require(set(grouped) == set(windows), "universe", "нет состава на всех сигналах", "UNKNOWN")

    records, summaries = [], {}
    seen, previous = set(), set()
    for signal in windows:
        pool = grouped[signal]
        ranked = sorted((natural(row["ordinal"], f"{signal}/{sid}"), sid) for sid, row in pool.items() if row["active"] == "1")
        active = [sid for _, sid in ranked]
        active_set = set(active)
        require([rank for rank, _ in ranked] == list(range(1, 17)) and active == sorted(active),
                signal, "активный порядок не соответствует ordinal и правилу R58")
        require(set(pool) == seen | active_set and all(row["ordinal"] == "" for sid, row in pool.items() if sid not in active_set),
                signal, "известные выпуски расходятся с префиксом составов")
        first = [sid for sid in active if sid not in seen]
        returned = [sid for sid in active if sid in seen and sid not in previous]
        departures = sorted(previous - active_set)
        unknown_active, unknown_if_held = [], []
        outside = sorted(pool.keys() - active_set)
        for sid in (*active, *outside):
            member = sid in active_set
            mark = marks_by_key[signal, sid]
            state = quotes[signal, sid]["status"]
            if state == "UNKNOWN":
                (unknown_active if member else unknown_if_held).append(sid)
                scope = "ALWAYS" if member else "IF_HELD"
            else:
                scope = "NO_PROJECTION_GAP"
            records.append(dict(
                signal=signal, security_id=sid, active=member, ordinal=pool[sid]["ordinal"],
                composition="REENTRY" if sid in returned else "FIRST_ENTRY" if sid in first else "CONTINUING" if member else "INACTIVE",
                required="ALWAYS" if member else "IF_HELD", projection_status=state,
                source_admission=mark["admission"], source_strict_status=mark["strict_status"],
                mark_status=mark["mark_status"], missing_dependency=scope,
            ))
        summaries[signal] = dict(
            signal=signal, execution_key=windows[signal][0], known_keys=len(pool), active_count=len(active),
            active_ids_in_order=" ".join(active), first_entry_count=len(first), first_entry_ids=" ".join(first),
            reentry_count=len(returned), reentry_ids=" ".join(returned), newly_inactive_ids=" ".join(departures),
            possible_exits_count=len(outside), projection_unknown_always_ids=" ".join(unknown_active),
            projection_unknown_if_held_ids=" ".join(unknown_if_held),
            strict_unknown_active_count=sum(marks_by_key[signal, sid]["strict_status"] == "UNKNOWN" for sid in active),
            own_account_available="UNKNOWN", authorization="NOT_GRANTED",
        )
        previous, seen = active_set, set(pool)
    return records, summaries


def slot_checks(rows, windows, signals):
    require(len(rows) == 126, "calendar", "нет 126 закрытых мест", "UNKNOWN")
    windows_by_stage = {
        "prefix": [(i, s, [d for d in days if d <= PREFIX_END]) for i, (s, days) in enumerate(windows.items(), start=1) if s < PREFIX_END],
        "year": [(i, s, days) for i, (s, days) in enumerate(windows.items(), start=1)],
    }
    prefix = windows_by_stage["prefix"]
    require(len(prefix) == 2 and sum(len(days) for _, _, days in prefix) == 22 and prefix[-1][2][-1] == PREFIX_END,
            "calendar/prefix", "нет общего префикса в 22 перехода")
    checked = []
    for regime, stage, model in product(("0", "1", "2"), ("prefix", "year"), MODELS):
        for ordinal, signal, days in windows_by_stage[stage]:
            expected = dict(
                slot=str(len(checked)+1), regime=regime, stage=stage, model=model, window=str(ordinal), signal=signal,
                execution=days[0], end=days[-1], transitions=str(len(days)), authorization="NOT_GRANTED",
            )
            actual = rows[len(checked)]
            require(all(actual.get(key) == value for key, value in expected.items()), f"calendar/{expected['slot']}",
                    "порядок, календарь или закрытый допуск расходится")
            summary = signals[signal]
            checked.append(dict(
                **expected, own_close_required=signal, price_phase_required="signal",
                active_keys_required=summary["active_count"], mark_if_held_outside_active=True,
                prior_same_close_if_held=True, check_nav_components=True,
                projection_unknown_always_ids=summary["projection_unknown_always_ids"],
                projection_unknown_if_held_ids=summary["projection_unknown_if_held_ids"],
                account_inputs="UNKNOWN",
            ))
    return checked
