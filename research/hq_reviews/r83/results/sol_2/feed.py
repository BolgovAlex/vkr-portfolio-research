"""Датированный перечень ключей дня без цены, события или состояния счета."""

from datetime import date


FIELDS = {"year", "signal", "date", "security_id", "ordinal", "event_rows"}
QUERY_FIELDS = {"year", "signal", "date", "active", "schedule", "rows"}
SCHEDULE_FIELDS = {"year", "signal", "next_session", "end", "slot", "replaced"}


class InvalidSlice(ValueError):
    def __init__(self, key, reason):
        super().__init__(reason)
        self.issue = {"key": key, "reason": reason}


def need(condition, key, reason):
    if not condition:
        raise InvalidSlice(key, reason)


def iso(value, key):
    try:
        day = date.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise InvalidSlice(key, "Недопустимая дата") from exc
    need(day.isoformat() == value, key, "Недопустимый формат даты")
    return value


def natural(raw, key):
    need(
        isinstance(raw, str) and raw.isascii() and raw.isdecimal()
        and (len(raw) == 1 or not raw.startswith("0")),
        key, "Ожидается целое неотрицательное поле CSV",
    )
    try:
        return int(raw)
    except ValueError as exc:
        raise InvalidSlice(key, "Недопустимый размер числа") from exc


def select(query):
    try:
        need(isinstance(query, dict) and query.keys() == QUERY_FIELDS, "query", "Неверные поля среза")
        year, signal, when = (query[name] for name in ("year", "signal", "date"))
        need(year in ("2019", "2021"), "year", "Ключ вне двух стартов")
        iso(signal, "signal")
        iso(when, "date")
        need(when[:4] == year and (signal[:4] == year or signal == f"{int(year) - 1}-12-31"),
             "date", "Дата или сигнал вне своего старта")
        schedule = query["schedule"]
        need(isinstance(schedule, dict) and schedule.keys() == SCHEDULE_FIELDS,
             "schedule", "Нужна полная строка одного окна")
        need(schedule["replaced"] in ("0", "1"), "schedule/replaced", "Неверная метка состава")
        need(schedule.get("year") == year and schedule.get("signal") == signal,
             "schedule", "Окно не относится к этому запрошенному сигналу")
        first, end = (iso(schedule.get(key), f"schedule/{key}") for key in ("next_session", "end"))
        need(
            first[:4] == end[:4] == year and signal < first <= when <= end,
            "date", "Дата вне дневного окна строго после своего сигнала",
        )
        need(1 <= natural(schedule.get("slot"), "schedule/slot") <= 12, "schedule/slot", "Неверный номер окна")
        active = query["active"]
        need(isinstance(active, list) and len(active) == 16 and
             all(isinstance(item, str) and item.strip() for item in active) and len(set(active)) == 16,
             "active", "Ожидаются 16 различных ключей по рангу")

        rows = query["rows"]
        need(isinstance(rows, list) and bool(rows), "rows", "Отсутствуют строки среза")
        coverage, by_rank = {}, {}
        for row in rows:
            need(isinstance(row, dict) and row.keys() == FIELDS, "rows", "Неверные поля строки ключа")
            security = row["security_id"]
            need(isinstance(security, str) and security.strip(), "rows/security_id", "Пустой код выпуска")
            key = f"{year}/{signal}/{when}/{security}"
            need((row["year"], row["signal"], row["date"]) == (year, signal, when),
                 key, "Строка другой даты, года или окна")
            need(security not in coverage, key, "Повтор ключа выпуска")
            coverage[security] = natural(row["event_rows"], f"{key}/event_rows")
            if row["ordinal"] != "":
                rank = natural(row["ordinal"], f"{key}/ordinal")
                need(1 <= rank <= 16 and rank not in by_rank, f"{key}/ordinal", "Неверный или повторный ранг")
                by_rank[rank] = security
        need(set(by_rank) == set(range(1, 17)), "active", "Нет полного набора рангов 1-16")
        need([by_rank[i] for i in range(1, 17)] == active, "active", "Состав не совпадает с рангами дня")
    except InvalidSlice as error:
        return {"status": "STOP", "issues": [error.issue]}

    ids = sorted(coverage)
    return {
        "status": "OK", "year": year, "signal": signal, "date": when, "active": list(active),
        "payload": {"ids": ids, "coverage": {security: coverage[security] for security in ids}},
    }
