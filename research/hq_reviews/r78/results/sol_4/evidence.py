"""Проверяет и соединяет только выданные таблицы прежней версии R70"""

import csv
import io
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256


BASE_SHA = "a8f9e38b6b6ebd6d7553b0bf5209d1171d1f83b0"
CYCLE = "research/hq_reviews/r78"
MANIFEST = f"{CYCLE}/role.sha256"
MANIFEST_SHA = "67aa3f1623714da8b2c55fce16e5b6c0f429332844a1f7be7bd2176c92ae14f3"
DAILY = "research/hq_reviews/r70/archive/daily.csv"
EXECUTION = "research/hq_reviews/r70/results/sol_4/output/execution.csv"
PERIODS, BATCHES = f"{CYCLE}/shared/periods.csv", f"{CYCLE}/shared/batches.csv"
INPUTS = (DAILY, EXECUTION, PERIODS, BATCHES, "research/hq_reviews/r70/DATA.md", f"{CYCLE}/HQ_REVIEW_R78.md",
          f"{CYCLE}/CONTRACT.md", f"{CYCLE}/REFERENCE_PROTOCOL.md", f"{CYCLE}/REFERENCE_ADMISSION.md")
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
START_USD = 100_000
FEE = Fraction(3, 10_000)
BP = 10_000
BOOK_KEY = ("year", "model", "execution")
MARKET_KEY = ("year", "execution", "security_id", "side")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read_inputs(repo):
    raw_manifest = (repo / MANIFEST).read_bytes()
    require(sha256(raw_manifest).hexdigest() == MANIFEST_SHA, "Изменилась опись R78")
    checks = {}
    for line in raw_manifest.decode("utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        require(name not in checks, f"Повтор в описи {name}")
        checks[name] = digest
    data = {}
    for name in INPUTS:
        raw = (repo / name).read_bytes()
        require(sha256(raw).hexdigest() == checks.get(name), f"Изменился закрепленный файл {name}")
        data[name] = raw
    return data, {MANIFEST: MANIFEST_SHA, **{name: checks[name] for name in INPUTS}}


def table(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def identify(row, fields):
    return tuple(row[name] for name in fields)


def indexed(rows, fields, label):
    result = {}
    for row in rows:
        key = identify(row, fields)
        require(key not in result, f"Повтор ключа {key} в {label}")
        result[key] = row
    return result


def calendar_and_nav(daily, periods):
    ticks = {(year, model): [] for year in YEARS for model in MODELS}
    nav = {}
    for row in daily:
        year, model, day = identify(row, ("year", "model", "date"))
        key = (year, model, day)
        require((year, model) in ticks and key not in nav, f"Неоднозначная оценка {key}")
        nav[key] = Fraction(row["nav_usd"])
        ticks[year, model].append(day)
    timeline = indexed(periods, ("year", "i"), "periods.csv")
    require(timeline.keys() == {(year, str(i)) for year in YEARS for i in range(13)}, "Неполная сетка периодов")
    years = {}
    for year in YEARS:
        dates = ticks[year, MODELS[0]]
        require(bool(dates) and dates == sorted(dates) and all(ticks[year, model] == dates for model in MODELS),
                f"Календарь трех книг расходится {year}")
        require(dates[0] == f"{int(year) - 1}-12-31" and dates[-1] == f"{year}-12-31",
                f"Годовые границы расходятся {year}")
        date_indices = {value: i for i, value in enumerate(dates)}
        from_day = dates[0]
        batch_dates = []
        for i in range(13):
            record = timeline[year, str(i)]
            end = record["end"]
            kind = "opening" if i == 0 else "closing" if i == 12 else "complete"
            require(record["start"] == from_day and end in date_indices and end > from_day and record["kind"] == kind and
                    date_indices[end] - date_indices[from_day] == int(record["sessions"]), f"Разрыв периода {year}/{i}")
            if i < 12:
                batch_dates.append(end)
            from_day = end
        require(from_day == dates[-1] and all(nav[year, model, dates[0]] == START_USD and
                                             nav[year, model, dates[-1]] > 0 for model in MODELS),
                f"Исходные или конечные оценки расходятся {year}")
        years[year] = {"start": dates[0], "end": dates[-1], "session_count": len(dates) - 1,
                       "batch_dates": batch_dates, "terminal": {model: nav[year, model, dates[-1]] for model in MODELS}}
    return years, nav


def checked_batch_index(batches, timeline, nav):
    indexed_batches = indexed(batches, BOOK_KEY, "batches.csv")
    expected = {(year, model, day) for year in YEARS for model in MODELS for day in timeline[year]["batch_dates"]}
    require(indexed_batches.keys() == expected, "Партии трех политик не соответствуют двенадцати датам каждого старта")
    for key, row in indexed_batches.items():
        year, _, day = key
        opening = day == timeline[year]["batch_dates"][0]
        require(row["signal"] < day and bool(row["signal"]) and row["strict_status"] == ("OK" if opening else "UNKNOWN") and
                Fraction(row["nav_after_usd"]) == nav[key], f"Привязка партии к сохраненной оценке не подтверждена {key}")
    return indexed_batches


def checked_execution(row):
    info = {name: row[name] for name in (*MARKET_KEY, "model", "signal", "ordinal")}
    side = info["side"]
    sent = int(row["sent"])
    limit = Fraction(row["limit_usd"])
    key = identify(row, (*BOOK_KEY, "security_id", "side"))
    require((side == "BUY" and sent > 0 or side == "SELL" and sent < 0) and limit > 0 and bool(row["security_id"]) and
            row["market_outcome"] == "UNKNOWN", f"Некорректная запись подачи {key}")
    if row["outcome"] == "UNKNOWN":
        require(row["fill_record"] == "ABSENT" and all(not row[name] for name in
                ("filled", "model_price_usd", "headroom_ratio", "headroom_bp", "nominal_usd", "fee_usd")),
                f"В неподтвержденной строке записано исполнение {key}")
        return {**info, "sent": sent, "limit_usd": limit, "archived_reference_status": row["reference_status"],
                "status": "UNKNOWN", "execution_price_usd": None}
    require(row["outcome"] == "FILLED" and row["fill_record"] == "PRESENT" and
            row["reference_status"] == "OWN_MODEL_EXECUTION_PRICE", f"Не подтвержден собственный условный источник {key}")
    filled = int(row["filled"])
    price = Fraction(row["model_price_usd"])
    require(filled == sent and price > 0, f"Некорректный архивный объем или цена {key}")
    direction = 1 if side == "BUY" else -1
    headroom = direction * (limit - price) / price
    nominal = abs(filled) * price
    fee = nominal * FEE
    require(headroom >= 0 and headroom == Fraction(row["headroom_ratio"]) and headroom * BP == Fraction(row["headroom_bp"]) and
            nominal == Fraction(row["nominal_usd"]) and fee == Fraction(row["fee_usd"]), f"Расходятся лимит, номинал или комиссия {key}")
    return {**info, "status": "FILLED", "price_usd": price, "limit_usd": limit, "quantity": abs(filled),
            "headroom": headroom, "nominal_usd": nominal, "fee_usd": fee,
            "cost_coefficient": nominal * (1 + direction * FEE)}


def execution_keys(executions, batch_index):
    submitted = indexed(executions, (*BOOK_KEY, "security_id", "side"), "execution.csv")
    known_by_market = defaultdict(list)
    observed_by_batch = defaultdict(list)
    unknown = []
    for source in submitted.values():
        key = identify(source, BOOK_KEY)
        require(key in batch_index and source["signal"] == batch_index[key]["signal"], f"Подача вне закрепленной партии {key}")
        row = checked_execution(source)
        if row["status"] == "UNKNOWN":
            unknown.append(row)
        else:
            known_by_market[identify(row, MARKET_KEY)].append(row)
            observed_by_batch[key].append(row)
    for key, batch in batch_index.items():
        rows = observed_by_batch[key]
        buy, sell = (sum((row["nominal_usd"] for row in rows if row["side"] == side), Fraction(0)) for side in ("BUY", "SELL"))
        require(buy == Fraction(batch["buy_usd"]) and sell == Fraction(batch["sell_usd"]) and
                buy + sell == Fraction(batch["gross_usd"]) and sum(row["fee_usd"] for row in rows) == Fraction(batch["fees_usd"]),
                f"Номиналы и комиссия не сверились с партией {key}")
    known = []
    for key, rows in sorted(known_by_market.items()):
        prices = {row["price_usd"] for row in rows}
        require(len(prices) == 1, f"В книгах различаются условные цены {key}")
        by_model = {row["model"]: row for row in rows}
        require(len(by_model) == len(rows), f"Повтор исполнения внутри книги {key}")
        headroom = min(row["headroom"] for row in rows)
        known.append({**dict(zip(MARKET_KEY, key)), "price_usd": next(iter(prices)), "headroom": headroom,
                      "limiting_models": " ".join(model for model in MODELS if model in by_model and
                                                  by_model[model]["headroom"] == headroom),
                      "quantities": {model: by_model[model]["quantity"] if model in by_model else 0 for model in MODELS},
                      "costs": {model: by_model[model]["cost_coefficient"] if model in by_model else Fraction(0) for model in MODELS},
                      "limits": {model: by_model[model]["limit_usd"] if model in by_model else None for model in MODELS}})
    return known, sorted(unknown, key=lambda row: identify(row, (*BOOK_KEY, "security_id", "side")))


def load_archive(repo):
    data, hashes = read_inputs(repo)
    timeline, nav = calendar_and_nav(table(data[DAILY]), table(data[PERIODS]))
    batches = checked_batch_index(table(data[BATCHES]), timeline, nav)
    keys, unknown = execution_keys(table(data[EXECUTION]), batches)
    return hashes, timeline, batches, keys, unknown
