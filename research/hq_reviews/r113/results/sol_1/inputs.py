"""Чтение опубликованных таблиц без вызова движка TEST."""

import csv
import gzip
import json
from collections import Counter, defaultdict


LEDGER = (
    "model,budget,step,nav,opening,initial_reserve,conditional_reserve,reserve,action,gate,required,"
    "confirmed,orders,fills,gross,mark_value,fee,slippage,earned,revaluation,paid,sales,cash,claims,"
    "nav_after,guarantee80,guarantee10,old80,old10,before_rights80,before_rights10,trade80,trade10,close80,close10"
)
ORDERS = (
    "model,budget,step,key,active,selected,mark,old,target,initial,limit,required,conditional,sent,"
    "price,filled,after,close,units,dividend,sale"
)
LEDGER_TEXT = {"model", "action", "gate"}
LEDGER_OPTIONAL = {"conditional_reserve", "required", "confirmed", "guarantee80", "guarantee10"}
ORDER_OPTIONAL = {"limit", "required", "price"}


def rows(path, fields, texts, optional):
    from blocks import integer

    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        csvfile = csv.DictReader(stream)
        if csvfile.fieldnames != fields.split(","):
            raise ValueError(f"STOP: заголовок {path.name} расходится с контрактом")
        for raw in csvfile:
            if None in raw or any(v is None for v in raw.values()):
                raise ValueError(f"STOP: форма строки {csvfile.line_num} в {path.name}")
            yield {
                k: v if k in texts else None if v == "" and k in optional else integer(raw, k)
                for k, v in raw.items()
            }


def load(source):
    from blocks import FIRST, MODELS, PAST_END

    by_model = {model: [] for model in MODELS}
    for row in rows(source / "ledger.csv.gz", LEDGER, LEDGER_TEXT, LEDGER_OPTIONAL):
        if row["model"] not in by_model or row["budget"] != 1:
            raise ValueError("STOP: неверный счет или бюджет в ledger")
        by_model[row["model"]].append(row)
    for model, records in by_model.items():
        steps = [r["step"] for r in records]
        if steps != list(range(FIRST, PAST_END)):
            flag = "UNKNOWN" if steps == sorted(set(steps)) and set(steps) <= set(range(FIRST, PAST_END)) else "STOP"
            raise ValueError(f"{flag}: нарушен календарь ledger {model}")

    orders = defaultdict(dict)
    for row in rows(source / "orders.csv.gz", ORDERS, {"model", "key"}, ORDER_OPTIONAL):
        model, step, key = row["model"], row["step"], row["key"]
        if (model not in by_model or not FIRST <= step < PAST_END or row["budget"] != 1
                or not key.strip() or key in orders[model, step]):
            raise ValueError(f"STOP: неверный или повторный ключ orders {model}/{step}/{key}")
        orders[model, step][key] = row
    expected = {(model, step) for model in MODELS for step in range(FIRST, PAST_END)}
    if orders.keys() != expected:
        raise ValueError("UNKNOWN: отсутствуют блоки orders")

    status = json.loads((source / "status.json").read_text(encoding="utf-8"))
    if status["stopped"]:
        raise ValueError("STOP: штаб сохранил техническую остановку цепочки")
    gates = {model: dict(Counter(r["gate"] for r in by_model[model])) for model in MODELS}
    if gates != status["gates"]:
        raise ValueError("STOP: счетчик допусков не совпадает с status.json")
    return by_model, dict(orders)
