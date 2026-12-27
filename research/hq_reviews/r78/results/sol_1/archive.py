"""Прием только выданной сетки партий и календаря R78"""

import csv
import io
from datetime import date
from fractions import Fraction as F

from turnover import Batch


YEARS = ("2019", "2020", "2021")
MODELS = ("B", "H", "M")
START = F(100_000)
ARCHIVE_FEE = F(3, 10_000)


class ArchiveIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise ArchiveIssue(status, key, reason)


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def dates(text, key):
    try:
        parsed = date.fromisoformat(text)
    except (TypeError, ValueError) as error:
        raise ArchiveIssue("STOP", key, "Неверная дата") from error
    require(parsed.isoformat() == text, key, "Дата вне формата YYYY-MM-DD")
    return text


def calendar(periods):
    segments = {}
    for row in rows(periods):
        year, index = row["year"], int(row["i"])
        key = f"{year}/{index}"
        require(year in YEARS and index in range(13) and (year, index) not in segments, key,
                "Неверный или повторный интервал")
        kind = "opening" if index == 0 else "closing" if index == 12 else "complete"
        begin, end = dates(row["start"], key), dates(row["end"], key)
        require(row["kind"] == kind and begin < end and int(row["sessions"]) > 0, key, "Разметка интервала расходится с протоколом")
        segments[year, index] = (begin, end)

    executions = {}
    for year in YEARS:
        for index in range(13):
            require((year, index) in segments, f"{year}/{index}", "Пропущен интервал", "UNKNOWN")
        annual = [segments[year, index] for index in range(13)]
        require(annual[0][0] == f"{int(year) - 1}-12-31" and annual[-1][1] == f"{year}-12-31"
                and all(left[1] == right[0] for left, right in zip(annual, annual[1:])),
                year, "Годовые границы расходятся с сеткой")
        executions[year] = tuple(end for _, end in annual[:12])
    return executions


def usd(row, field, key):
    value = row.get(field)
    require(value is not None and value != "", key, f"Пропущена сумма {field}", "UNKNOWN")
    try:
        return F(value)
    except (ValueError, ZeroDivisionError) as error:
        raise ArchiveIssue("STOP", key, f"Неверная сумма {field}") from error


def read_batches(batches, periods) -> dict[tuple[str, str], list[Batch]]:
    scheduled = calendar(periods)
    keyed = {}
    for row in rows(batches):
        year, model = row["year"], row["model"]
        key = f"{year}/{model}/{row['execution']}"
        signal, execution = dates(row["signal"], key), dates(row["execution"], key)
        row_key = year, model, execution
        require(year in YEARS and model in MODELS and execution in scheduled[year] and row_key not in keyed,
                key, "Партия вне сетки или ключ повторен")
        require(f"{int(year) - 1}-12-31" <= signal < execution, key, "Неверная дата сигнала")
        buy, sell, gross, fees, nav, proxy = (
            usd(row, field, key) for field in ("buy_usd", "sell_usd", "gross_usd", "fees_usd", "nav_after_usd", "pre_proxy_usd")
        )
        require(buy >= 0 and sell >= 0 and gross == buy + sell and fees == ARCHIVE_FEE * gross
                and nav > 0 and proxy == nav + fees, key, "Расходятся номинал, комиссия или прокси капитала")
        fixed = execution == scheduled[year][0]
        status = row.get("strict_status")
        require(status not in (None, ""), key, "Пропущен статус капитала до партии", "UNKNOWN")
        require(status == ("OK" if fixed else "UNKNOWN"), key, "Статус предторгового капитала расходится с выдачей")
        if fixed:
            require(proxy == START and sell == 0 and signal == f"{int(year) - 1}-12-31",
                    key, "Не совпала подтвержденная начальная партия")
        keyed[row_key] = Batch(year, model, signal, execution, gross, proxy, fixed)

    result = {}
    for year, executions in scheduled.items():
        for model in MODELS:
            for day in executions:
                require((year, model, day) in keyed, f"{year}/{model}/{day}", "Пропущена партия", "UNKNOWN")
            result[year, model] = [keyed[year, model, day] for day in executions]
        require(all(len({keyed[year, model, day].signal for model in MODELS}) == 1 for day in executions),
                year, "Даты сигналов расходятся между книгами")
    return result
