"""Структурные зависимости для одной датированной фазы R85"""

from datetime import date


YEARS = ("2019", "2021")
PHASES = ("CLOSE", "MARK")
GROUPS = ("NEW", "KEEP", "EXIT", "OLD")
RANKS = frozenset(range(1, 17))
SCHEDULE_FIELDS = frozenset(("year", "signal", "next_session", "end", "slot", "replaced"))
MARK_FIELDS = frozenset(("year", "signal", "security_id", "ordinal"))
CLOSE_FIELDS = MARK_FIELDS | {"date", "event_rows"}
COVERAGE_FIELDS = (
    "year", "signal", "date", "phase", "security_id", "group", "first",
    "incoming_possible", "order_possible", "price_possible",
)


class InvalidSlice(Exception):
    def __init__(self, status, key, reason):
        self.status = status
        self.issue = {"key": key, "reason": reason}


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise InvalidSlice(status, key, reason)


def iso(value, key):
    need(isinstance(value, str), key, "Ожидается дата ISO")
    try:
        day = date.fromisoformat(value)
    except ValueError as error:
        raise InvalidSlice("STOP", key, "Неверная дата ISO") from error
    need(day.isoformat() == value, key, "Неверный формат даты")
    return day


def natural(value, key):
    need(isinstance(value, str) and value.isascii() and value.isdecimal(),
         key, "Ожидается десятичное целое без знака")
    return int(value)


def window_slot(row, year):
    need(isinstance(row, dict) and row.keys() == SCHEDULE_FIELDS, "schedule", "Неверные поля окна")
    signal, first, end = (iso(row[name], f"schedule/{name}") for name in ("signal", "next_session", "end"))
    start = date(int(year) - 1, 12, 31)
    slot = natural(row["slot"], "schedule/slot")
    need(row["year"] == year and start <= signal < first <= end and first.year == end.year == int(year),
         "schedule", "Неверные даты или год окна")
    need(1 <= slot <= 12 and (signal == start) == (slot == 1) and row["replaced"] in ("0", "1"),
         "schedule/slot", "Неверный номер или признак окна")
    return slot


def codes(values, key, length=None):
    need(isinstance(values, list) and all(isinstance(code, str) and code.strip() == code and code
                                          for code in values),
         key, "Ожидается список кодов выпуска")
    result = set(values)
    need(len(result) == len(values) and (length is None or len(result) == length),
         key, "Неверное число кодов или повтор")
    return result


def read_keys(rows, year, signal, when, phase):
    scope = f"{year}/{when}/{phase}"
    need(isinstance(rows, list), scope, "Ожидается список строк проекции")
    fields = MARK_FIELDS if phase == "MARK" else CLOSE_FIELDS
    by_rank = {}
    observed = set()
    for row in rows:
        need(isinstance(row, dict) and row.keys() == fields, scope, "Неверные поля строки ключа")
        code = row["security_id"]
        need(isinstance(code, str) and code and code.strip() == code, scope, "Неверный код выпуска")
        key = f"{scope}/{code}"
        need((row["year"], row["signal"], row.get("date", signal)) == (year, signal, when),
             key, "Строка другой фазы, даты или окна")
        need(code not in observed, key, "Повтор ключа выпуска")
        observed.add(code)
        if phase == "CLOSE":
            natural(row["event_rows"], f"{key}/event_rows")
        if row["ordinal"] != "":
            rank = natural(row["ordinal"], f"{key}/ordinal")
            need(rank in RANKS and rank not in by_rank, f"{key}/ordinal", "Неверный или повторный ранг")
            by_rank[rank] = code
    return observed, by_rank


def active_at_mark(rows, year, signal):
    """Восстановить порядок текущего состава из сигнальной проекции"""
    _, ranked = read_keys(rows, year, signal, signal, "MARK")
    need(ranked.keys() == RANKS, f"{year}/{signal}/MARK/ordinal",
         "Нет полного набора рангов 1-16", "UNKNOWN")
    return [ranked[rank] for rank in range(1, 17)]


def classify(phase, first, active, previous, code):
    """Флаги на всех ветках, достигших рассматриваемой фазы"""
    in_active, in_previous = code in active, code in previous
    if in_active:
        group = "KEEP" if in_previous else "NEW"
    else:
        group = "EXIT" if in_previous else "OLD"
    upper = in_active or in_previous
    return {
        "group": group,
        "first": int(first),
        "incoming_possible": int(in_previous or (phase == "CLOSE" and not first and in_active)),
        "order_possible": int(upper and (phase == "MARK" or first)),
        "price_possible": int(upper),
    }


def process(request):
    """Принять одно окно, предыдущий состав, прежние ключи и строки одной фазы"""
    try:
        required = {"year", "signal", "date", "phase", "schedule", "previous", "active", "seen_before", "rows"}
        need(isinstance(request, dict) and request.keys() == required, "request", "Неверные поля среза")
        year, signal, when, phase = (request[key] for key in ("year", "signal", "date", "phase"))
        need(year in YEARS and phase in PHASES, "request", "Год или фаза вне R85")
        iso(when, "date")
        schedule = request["schedule"]
        slot = window_slot(schedule, year)
        need(signal == schedule["signal"], "signal", "Сигнал запроса не совпал с окном")
        if phase == "MARK":
            need(when == signal, "date", "MARK относится к дате сигнала")
        else:
            need(schedule["next_session"] <= when <= schedule["end"], "date", "CLOSE вне текущего окна")
        first = phase == "CLOSE" and when == schedule["next_session"]

        active = codes(request["active"], "active", 16)
        seen = codes(request["seen_before"], "seen_before")
        prior = request["previous"]
        if slot == 1:
            need(prior is None and not seen, "previous", "Первый сигнал требует пустой истории")
            previous = set()
        else:
            need(prior is not None, "previous", "Нет предыдущего состава", "UNKNOWN")
            need(isinstance(prior, dict) and prior.keys() == {"schedule", "active"},
                 "previous", "Неверные поля предыдущего окна")
            need(window_slot(prior["schedule"], year) == slot - 1 and prior["schedule"]["end"] == signal,
                 "previous/schedule", "Нужен состав непосредственно предшествующего окна")
            previous = codes(prior["active"], "previous/active", 16)
            need(previous <= seen, "seen_before", "История не содержит все ключи предыдущего состава")

        key = f"{year}/{when}/{phase}"
        observed, ranked = read_keys(request["rows"], year, signal, when, phase)
        expected = active | seen
        extra = observed - expected
        need(not extra, key if not extra else f"{key}/{min(extra)}", "Ключ вне накопительного состава")
        missing = expected - observed
        need(not missing, key if not missing else f"{key}/{min(missing)}",
             "Отсутствует строка накопительного состава", "UNKNOWN")
        given_ranks = dict(enumerate(request["active"], 1))
        if ranked != given_ranks:
            wrong = min(rank for rank in ranked.keys() | given_ranks.keys() if ranked.get(rank) != given_ranks.get(rank))
            raise InvalidSlice("STOP", f"{key}/ordinal/{wrong}", "Порядок состава расходится с отметками сигнала")

        coverage = [
            dict(year=year, signal=signal, date=when, phase=phase, security_id=code,
                 **classify(phase, first, active, previous, code))
            for code in sorted(observed)
        ]
        closing = sorted(active | previous) if phase == "CLOSE" else None
        return dict(status="OK", coverage=coverage, closing_possible=closing, issues=[])
    except InvalidSlice as error:
        return dict(status=error.status, coverage=[], closing_possible=None, issues=[error.issue])
