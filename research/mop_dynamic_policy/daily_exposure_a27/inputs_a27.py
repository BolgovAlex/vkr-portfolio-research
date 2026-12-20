"""Проверка Git-входов A27 и календаря сохраненных книг."""
import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
A25 = ROOT.parent / "observed_revaluation_a25"
HQ = "542dd11e9d8fb2917e6028e9492f7c423458be56"
BASE = "f434111fe22c259a61ba0f2f3e01042a452af96c"
BOOK_NAMES = {"historical_standard": "H", "boosted_standard": "B", "markowitz_standard": "M"}
MODELS = ("H", "B", "M")
ORIGIN = "2019-12-31"
END = "2020-12-31"
D = Decimal
ZERO = D(0)
FEE = D("0.0003")
CASH_FIELDS = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd")


@dataclass(frozen=True)
class Fill:
    sid: str
    qty: Decimal
    price: Decimal
    fee: Decimal
    limit: Decimal


@dataclass(frozen=True)
class Book:
    name: str
    daily: dict
    signals: dict
    fills: dict


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(value):
    return sha256(value).hexdigest()


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"), newline="")))


def as_json(data):
    return json.loads(data, parse_float=Decimal)


def unique(rows, key, label):
    result = {}
    for row in rows:
        k = key(row)
        need(k not in result, f"{label}: повтор {k}")
        result[k] = row
    return result


def money(value):
    n = D(value)
    need(n.is_finite(), f"Не определена сумма {value}")
    return n


def units(value):
    n = money(value)
    need(n == n.to_integral_value(), f"Не целое количество {value}")
    return n


def read_inputs(repo):
    pins = json.loads((ROOT / "inputs.json").read_bytes())
    flat, raw = {}, {}
    for group in pins.values():
        for key, pin in group["files"].items():
            address = f"{group['rev']}:{pin['path']}"
            need(git(repo, "rev-parse", address).strip().decode() == pin["git_blob"], f"{key}: Git blob")
            value = git(repo, "show", address)
            need(digest(value) == pin["sha256"], f"{key}: SHA-256")
            flat[key] = pin
            raw[key] = value
    need(pins["hq"]["rev"] == HQ and pins["base"]["rev"] == BASE, "Ревизии задания и исходной книги")
    hq = json.loads(raw["r18_pins"])
    for key in ("a25_cash", "a25_components", "a25_issues", "a25_orders", "a25_stages"):
        need(hq[flat[key]["path"]] == flat[key]["sha256"], f"{key}: контроль R18")
    for key in ("close", "r18_pins", "a25_inputs_code", "a25_market_code"):
        actual = git(repo, "rev-parse", f"{HQ}:{flat[key]['path']}").strip().decode()
        need(actual == flat[key]["git_blob"], f"{key}: совпадение с заданием")
    previous = json.loads(raw["a25_manifest"])["base"]["files"]
    need(all(previous[k] == v for k, v in pins["base"]["files"].items()), "Байты исходных входов A25")
    settings = as_json(raw["ledger_settings"])
    need(money(settings["initial_capital_usd"]) == 100000 and money(settings["commission_bps_per_side"]) / 10000 == FEE,
         "Начальный капитал и комиссия")
    return raw, {key: group["rev"] for key, group in pins.items()}


def market_primitives(raw):
    # Нормализация A25 параметризована календарными ключами, расчет книги из A25 не импортируется
    for member, key in (("inputs_a25.py", "a25_inputs_code"), ("market_inputs.py", "a25_market_code")):
        need((A25 / member).read_bytes() == raw[key], f"{member}: код A25 в рабочей копии")
    sys.path.insert(0, str(A25))
    import market_inputs
    need(Path(market_inputs.__file__).resolve() == A25 / "market_inputs.py", "Путь к нормализации A25")
    return market_inputs


def stamp(text):
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    need(t.utcoffset() is not None, "Метка без часового пояса")
    return t


def calendar(raw):
    sessions = unique((r for r in csv_rows(raw["sessions"]) if ORIGIN <= r["session_date"] <= END),
                      lambda r: r["session_date"], "Сессии")
    dates = sorted(sessions)
    executions = {day: dates[i + 1] for i, day in enumerate(dates[:-1])
                  if sessions[day]["monthly_signal_at_utc"] and day <= "2020-11-30"}
    need(len(dates) == 254 and dates[0] == ORIGIN and dates[-1] == END, "Начальная строка и 253 сессии")
    need(len(executions) == 12 and executions[ORIGIN] == "2020-01-02"
         and executions["2020-11-30"] == "2020-12-01", "12 архивных окон")
    for date in dates:
        need(stamp(sessions[date]["close_at_utc"]) <= stamp(sessions[date]["daily_bar_available_at_utc"]),
             f"{date}: время доступности Close")
    clearing = unique((r for r in csv_rows(raw["trade_dates"]) if ORIGIN <= r["trade_date"] <= END),
                       lambda r: r["trade_date"], "Расчеты")
    return dates, sessions, executions, clearing


def books(raw, dates, executions):
    archive = as_json(raw["book"])["branches"]
    reference = unique(csv_rows(raw["a25_orders"]), lambda x: (x["model"], x["signal"], x["security_id"]),
                       "465 подач A25")
    need(len(reference) == 465, "Все исходные подачи A25")
    result = {}
    for name, model in BOOK_NAMES.items():
        book = archive[name]
        daily = unique(book["daily"], lambda x: x["date"], f"{model} дневная книга")
        need(list(daily) == dates and book["signals"].keys() == executions.keys(), f"{model}: окно книги")
        initial = daily[ORIGIN]
        need(all(money(initial[k]) == v for k, v in (
            ("nav_usd", 100000), ("settled_cash_usd", 100000), ("unsettled_sales_usd", 0),
            ("dividend_receivables_usd", 0), ("marked_positions_usd", 0),
        )) and not initial["position_count"] and not initial["receivable_count"]
            and not book["signals"][ORIGIN]["positions"], f"{model}: условие на начало")
        existing = unique(book["fills"], lambda x: (x[0], x[1]), f"{model} исполнения")
        batches = unique(book["submitted"], lambda x: x[0], f"{model} пакеты")
        need(batches.keys() == executions.keys(), f"{model}: календарь подач")
        filled = {}
        for start, execution in executions.items():
            state = book["signals"][start]
            need(all(money(state[k]) == money(daily[start][k]) for k in ("nav_usd", *CASH_FIELDS)),
                 f"{model} {start}: состояния до подачи")
            actual = []
            seen = set()
            for sid, signed, limit in batches[start][2]:
                qty, bound = units(signed), money(limit)
                need(sid not in seen and qty and bound > 0, "Дубликат или невалидная подача")
                seen.add(sid)
                r = reference.pop((model, start, sid))
                need(r["execution"] == execution and units(r["signed_order"]) == qty
                     and money(r["order_limit_usd"]) == bound, f"{model} {start} {sid}: подача A25")
                fill = existing.pop((execution, sid), None)
                if fill is None:
                    need(r["status"] == "no_archived_fill" and units(r["archived_fill"]) == 0
                         and not r["fill_price_usd"] and money(r["commission_usd"]) == 0, "Архивный отказ")
                    continue
                q, price, fee = units(fill[2]), money(fill[3]), money(fill[4])
                need(q == qty == units(r["archived_fill"]) and r["status"] == "full"
                     and (price, fee) == (money(r["fill_price_usd"]), money(r["commission_usd"]))
                     and price > 0 and fee == abs(q) * price * FEE
                     and (price <= bound if q > 0 else price >= bound), "Зафиксированное исполнение")
                actual.append(Fill(sid, q, price, fee, bound))
            filled[execution] = tuple(actual)
        need(not existing, f"{model}: исполнение без подачи")
        result[model] = Book(model, daily, book["signals"], filled)
    need(not reference and sum(len(q) for b in result.values() for q in b.fills.values()) == 442,
         "Охват исходных исполнений")
    return result


def event_scope(books_by_model, dates):
    first = {}
    for book in books_by_model.values():
        for day in sorted(book.fills):
            for fill in book.fills[day]:
                first[fill.sid] = min(day, first.get(fill.sid, day))
    # Не исключаем дату по приблизительному остатку до обработки корпоративных событий
    return {day: {sid for sid, start in first.items() if start <= day} for day in dates[1:]}
