"""Проверки дневного сообщения и закрепленные зависимости"""

from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


REVIEWS = Path(__file__).resolve().parents[3]


def load_pinned(name, path, expected):
    source = REVIEWS / path
    if sha256(source.read_bytes()).hexdigest() != expected:
        raise ImportError(f"Контроль кода не пройден для {path}")
    spec = spec_from_file_location(name, source)
    module = module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    return module


r83 = load_pinned("_r97_sol_2_r83", "r83/results/sol_2/adapter.py",
                  "1f27e8154d6421ff2d569f24e5b017433a376f457c202ac5086f9fef6b71ffc7")
ledger = r83._load()
SYNTHETIC_IDS = r83.SYNTHETIC_IDS

MISSING_PRICE = (None, "", "UNKNOWN")


def required_price(row, name, scope):
    value = ledger.field(row, name, scope)
    key = f"{scope}/{name}"
    ledger.need(value not in MISSING_PRICE, key, "Отсутствует требуемая цена", "UNKNOWN")
    return ledger.integer(value, key, 1)


def check_close(close, stock, orders, when, calendar):
    """Проверить свидетельство исполнения Sol 4, включая нулевые ответы"""
    prices = ledger.obj(ledger.field(close, "prices_cents", "close"), "close/prices_cents")
    needed = stock.keys() | orders.keys()
    missing, extra = needed - prices.keys(), prices.keys() - needed
    if missing:
        raise ledger.Blocked("UNKNOWN", f"close/prices_cents/{min(missing)}", "Отсутствует требуемая отметка C")
    if extra:
        raise ledger.Blocked("STOP", f"close/prices_cents/{min(extra)}", "Цена вне позиций и подач")
    for security in prices:
        required_price(prices, security, "close/prices_cents")

    fills = ledger.rows_by_security(ledger.field(close, "fills", "close"), "close/fills")
    missing, extra = orders.keys() - fills.keys(), fills.keys() - orders.keys()
    if missing:
        raise ledger.Blocked("STOP", f"close/fills/{min(missing)}", "Нет ответа по заявке в полном пакете")
    if extra:
        raise ledger.Blocked("STOP", f"close/fills/{min(extra)}", "Ответ без исходной подачи")
    for security, fill in fills.items():
        key = f"close/fills/{security}"
        order = orders[security]
        change = ledger.integer(ledger.field(fill, "change", key), f"{key}/change")
        qty = ledger.integer(ledger.field(fill, "filled", key), f"{key}/filled")
        price = required_price(fill, "price_cents", key)
        fee = ledger.integer(ledger.field(fill, "fee_micro", key), f"{key}/fee_micro", 0)
        ledger.need(change == order["change"] and ledger.field(fill, "required_exit", key) is order["required_exit"],
                    key, "Ответ расходится с подачей")
        close_mark = prices[security]
        step = (price - close_mark) if change > 0 else (close_mark - price)
        # Условие на целый тик ceil(C / 1000) для неблагоприятных 10 б.п.
        ledger.need((step - 1) * 1000 < close_mark <= step * 1000, f"{key}/price_cents",
                    "Цена P расходится с направлением или округлением сдвига")
        inside_limit = (price - order["limit_cents"]) * change <= 0
        ledger.need(qty == (change if inside_limit else 0), f"{key}/filled",
                    "Исполнение или отказ противоречит цене и лимиту")
        ledger.need(fee == ledger.FEE_BP * abs(qty) * price, f"{key}/fee_micro", "Комиссия расходится с номиналом по P")
        release = ledger.field(fill, "release", key)
        if qty < 0:
            ledger.need(release is not None, f"{key}/release", "Нет срока выручки", "UNKNOWN")
            ledger.need(release == calendar.sale_dates(when)[1], f"{key}/release",
                        "Срок выручки расходится с календарем T+2")
        else:
            ledger.need(release is None, f"{key}/release", "Дата выручки без продажи")
    return prices, fills
