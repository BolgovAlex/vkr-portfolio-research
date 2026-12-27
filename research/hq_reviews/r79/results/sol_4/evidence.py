"""Читает готовые позиции, оценки и цены условных исполнений по описи ledger"""

import csv
import io
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256


BASE_SHA = "667befc6b4d16ecb31bdf8b2c286aa98ed4b2824"
CYCLE = "research/hq_reviews/r79"
MANIFEST = f"{CYCLE}/ledger.sha256"
MANIFEST_SHA = "7adb22537d13f9b98ada82dde903e60cdff01b1f3ec02af63e2405c1426b1ed5"
DAILY = "research/hq_reviews/r70/archive/daily.csv"
EXECUTION = "research/hq_reviews/r70/results/sol_4/output/execution.csv"
BATCHES = "research/hq_reviews/r78/shared/batches.csv"
SESSIONS = f"{CYCLE}/shared/sessions.csv"
HOLDINGS = f"{CYCLE}/shared/holdings.csv"
ACTIVE = f"{CYCLE}/shared/active.csv"
SIGNALS = f"{CYCLE}/decision_dates.csv"
INPUTS = (DAILY, EXECUTION, BATCHES, SESSIONS, HOLDINGS, ACTIVE, SIGNALS, f"{CYCLE}/ledger-paths.txt",
          f"{CYCLE}/HQ_REVIEW_R79.md", f"{CYCLE}/CONTRACT.md", f"{CYCLE}/BRIDGE_PROTOCOL.md", f"{CYCLE}/BRIDGE_ADMISSION.md")
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
YEAR_SESSIONS = {"2019": 253, "2020": 254, "2021": 253}
BOOK = ("year", "date", "model")
SIGNAL = ("year", "signal")
BATCH = ("year", "model", "execution")
FILL = (*BATCH, "security_id", "side")
PRICE_KEY = ("year", "date", "security_id")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def table(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def fields(row, names):
    return tuple(row[name] for name in names)


def index(rows, columns, label):
    picked = {}
    for row in rows:
        key = fields(row, columns)
        require(key not in picked, f"Повтор ключа {key} в {label}")
        picked[key] = row
    return picked


def read_inputs(repo):
    require((repo / MANIFEST).is_file(), f"Нет закрепленного входа {MANIFEST}")
    manifest = (repo / MANIFEST).read_bytes()
    require(sha256(manifest).hexdigest() == MANIFEST_SHA, "Изменилась опись ledger R79")
    checks = {}
    for line in manifest.decode("utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        require(name not in checks, f"Повтор пути в описи {name}")
        checks[name] = digest
    data = {}
    for name in INPUTS:
        require((repo / name).is_file(), f"Нет закрепленного входа {name}")
        raw = (repo / name).read_bytes()
        require(sha256(raw).hexdigest() == checks.get(name), f"Неверная версия входа {name}")
        data[name] = raw
    return data, {MANIFEST: MANIFEST_SHA, **{name: checks[name] for name in INPUTS}}


def checked_sessions(sessions, daily, signals):
    archive = index(daily, BOOK, "daily.csv")
    calendar = index(sessions, BOOK, "sessions.csv")
    decisions = index(signals, SIGNAL, "decision_dates.csv")
    require(calendar.keys() == archive.keys(), "Ключи календаря и дневных оценок расходятся")
    calendars = defaultdict(set)
    needed = defaultdict(set)
    for (year, day, model), row in calendar.items():
        require(year in YEARS and model in MODELS and row["signal"] in ("0", "1") and row["has_fills"] in ("0", "1"),
                f"Неверный ключ или флаг сессии {year}/{day}/{model}")
        count = int(row["positions"])
        require(count >= 0 and count == int(archive[year, day, model]["position_count"]),
                f"Число конечных позиций расходится {year}/{day}/{model}")
        require((row["signal"] == "1") == ((year, day) in decisions), f"Флаг сигнала расходится {year}/{day}/{model}")
        calendars[year, model].add(day)
        if row["has_fills"] == "1":
            needed[year, day].add(model)
    timeline = []
    for year in YEARS:
        days = sorted(calendars[year, MODELS[0]])
        require(len(days) == YEAR_SESSIONS[year] and days[0] == f"{int(year)-1}-12-31" and days[-1] == f"{year}-12-31" and
                all(calendars[year, model] == set(days) for model in MODELS), f"Сетка сессий расходится {year}")
        require(sum(y == year and day in calendars[year, MODELS[0]] for y, day in decisions) == 12,
                f"Нет двенадцати сигналов {year}")
        timeline.extend((year, day) for day in days)
    require(len(decisions) == 36, "Состав сигналов выходит за три старта")
    return timeline, archive, calendar, decisions, needed


def checked_holdings(holdings, timeline, calendar):
    domain = set(timeline)
    post = defaultdict(dict)
    for (year, day, issue), row in index(holdings, PRICE_KEY, "holdings.csv").items():
        require((year, day) in domain and bool(issue), f"Позиция вне сессии {year}/{day}/{issue}")
        before = tuple(int(row[f"pre_{model}"]) for model in MODELS)
        after = tuple(int(row[f"post_{model}"]) for model in MODELS)
        require(min(*before, *after) >= 0 and any((*before, *after)), f"Некорректная запись количества {year}/{day}/{issue}")
        if any(after):
            post[year, day][issue] = after
    for year, day in timeline:
        for i, model in enumerate(MODELS):
            actual = sum(lots[i] > 0 for lots in post.get((year, day), {}).values())
            require(actual == int(calendar[year, day, model]["positions"]), f"Не сходится число позиций {year}/{day}/{model}")
            if day == f"{int(year)-1}-12-31":
                require(actual == 0, f"Начальная книга непуста {year}/{model}")
    return post


def checked_active(active, decisions):
    basket = defaultdict(list)
    for key, row in index(active, (*SIGNAL, "security_id"), "active.csv").items():
        year, signal, issue = key
        require((year, signal) in decisions and bool(issue) and row["replaced"] in ("0", "1"), f"Неверная строка состава {key}")
        basket[year, signal].append((int(row["ordinal"]), issue))
    require(basket.keys() == decisions.keys(), "Сигналы и составы не совпадают")
    for key, rows in basket.items():
        rows.sort()
        require([ordinal for ordinal, _ in rows] == list(range(1, 17)), f"Неверный порядок состава {key}")
    return basket


def unique_anchor_candidates(prices):
    unique = {}
    conflicts = {}
    for key, observations in prices.items():
        values = {row["model_price_usd"] for row in observations}
        if len(values) == 1:
            unique[key] = next(iter(values))
        else:
            conflicts[key] = sorted(values)
    return unique, conflicts


def checked_prices(execution, batches, decisions, timeline, flagged):
    domain = set(timeline)
    first_after = {earlier: later for earlier, later in zip(timeline, timeline[1:]) if earlier[0] == later[0]}
    valid_batches = index(batches, BATCH, "batches.csv")
    require(len(valid_batches) == len(decisions) * len(MODELS), "Неверное число партий")
    seen_signals = set()
    for key, row in valid_batches.items():
        year, model, execution_date = key
        signal_key = (year, row["signal"])
        require(model in MODELS and signal_key in decisions and first_after.get(signal_key) == (year, execution_date),
                f"Дата партии не является следующей сессией {key}")
        identity = (*signal_key, model)
        require(identity not in seen_signals, f"Повтор партии для сигнала {identity}")
        seen_signals.add(identity)

    prices = defaultdict(list)
    confirmed_batches = defaultdict(set)
    unconfirmed = []
    for key, row in index(execution, FILL, "execution.csv").items():
        year, model, day, issue, side = key
        batch = valid_batches.get((year, model, day))
        require(batch is not None and batch["signal"] == row["signal"] and (year, day) in domain and bool(issue) and
                side in ("BUY", "SELL"), f"Запись исполнения вне партии {key}")
        if row["outcome"] == "UNKNOWN":
            require(row["fill_record"] == "ABSENT" and not row["filled"] and not row["model_price_usd"],
                    f"Пропуск исполнения противоречив {key}")
            unconfirmed.append({"year": year, "date": day, "model": model, "security_id": issue, "side": side,
                                "status": "UNKNOWN", "reference_status": row["reference_status"]})
            continue
        require(row["outcome"] == "FILLED" and row["fill_record"] == "PRESENT" and row["reference_status"] == "OWN_MODEL_EXECUTION_PRICE",
                f"Нет собственной архивной цены {key}")
        value = Fraction(row["model_price_usd"])
        qty = int(row["filled"])
        require(value > 0 and (qty > 0 if side == "BUY" else qty < 0), f"Некорректная цена или количество исполнения {key}")
        confirmed_batches[year, day].add(model)
        prices[year, day, issue].append({"model": model, "side": side, "filled": qty, "model_price_usd": value})
    require(confirmed_batches == flagged, "Архив и календарь расходятся по наличию исполнения")
    return prices, unconfirmed


def load_ledger(repo):
    data, hashes = read_inputs(repo)
    days, archive, calendar, decisions, flagged = checked_sessions(table(data[SESSIONS]), table(data[DAILY]), table(data[SIGNALS]))
    post = checked_holdings(table(data[HOLDINGS]), days, calendar)
    active = checked_active(table(data[ACTIVE]), decisions)
    prices, unconfirmed = checked_prices(table(data[EXECUTION]), table(data[BATCHES]), decisions, days, flagged)
    return hashes, days, archive, post, active, prices, unconfirmed
