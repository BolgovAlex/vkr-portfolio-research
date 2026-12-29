"""Одно учебное закрытие по отдельным C и P"""

import importlib.util
import sys
from pathlib import Path

from r97_sol4_prices import YEARS, Issue, check, commission, identifier, shifted_price, within_limit


def _load_helpers():
    path = Path(__file__).resolve().parents[3] / "r82/results/sol_4/adapter.py"
    spec = importlib.util.spec_from_file_location("r97_sol4_r82_close_helpers", path)
    if spec is None or spec.loader is None:
        raise ImportError("Недоступны правила прежнего календаря и счета")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_helpers = _load_helpers()


def _check_ids(request: dict) -> None:
    """Граница кодов R83 распространяется и на неиспользованные строки среза"""

    account = request["account"]
    mappings = [("prices_cents", request["prices_cents"])]
    lists = [("orders", request["orders"])]
    if isinstance(account, dict):
        mappings.extend((f"account/{field}", account.get(field)) for field in ("stock", "marks_cents"))
        lists.extend((f"account/{field}", account.get(field)) for field in ("unsettled", "rights", "paid_at_close"))
    for name, entries in mappings:
        if isinstance(entries, dict):
            for issue in entries:
                identifier(issue, name)
    for name, rows in lists:
        if isinstance(rows, list):
            for index, row in enumerate(rows):
                if isinstance(row, dict) and "security_id" in row:
                    identifier(row["security_id"], f"{name}/{index}/security_id")


def _close(request: dict) -> dict:
    model, day, signal, previous, scope = _helpers.frame(request)
    stock, cash = _helpers.account_parts(request["account"], model, previous, scope)
    orders = _helpers.order_index(request["orders"], stock, cash, previous == signal)
    prices = request["prices_cents"]
    check(isinstance(prices, dict), "prices_cents", "EXPECTED_CURRENT_PRICE_MAP")
    marks = {}
    for security in sorted(stock.keys() | orders.keys()):
        key = f"prices_cents/{security}"
        value = prices.get(security)
        if value is None or value == "UNKNOWN":
            raise Issue("UNKNOWN", key, "CLOSE_PRICE_MISSING")
        marks[security] = _helpers.whole(value, key, 1)
    fills = []
    for security, order in sorted(orders.items()):
        change, limit = order["change"], order["limit_cents"]
        execution = shifted_price(marks[security], change)
        check(execution > 0, f"orders/{security}/price_cents", "NONPOSITIVE_EXECUTION_PRICE")
        filled = change if within_limit(execution, change, limit) else 0
        release = _helpers.sale_timeline(scope, day)["release"] if filled < 0 else None
        fills.append({
            "security_id": security, "change": change, "filled": filled, "price_cents": execution,
            "fee_micro": commission(filled, execution), "required_exit": order["required_exit"], "release": release,
        })
    return {"status": "OK", "prices_cents": marks, "fills": fills}


def process(request):
    """Проверяет один датированный запрос, без изменения входного счета"""

    try:
        check(isinstance(request, dict) and request.get("op") == "close", "op", "EXPECTED_CLOSE")
        check(request.get("synthetic") is True, "synthetic", "SYNTHETIC_INPUT_REQUIRED")
        unexpected = request.keys() - _helpers.REQUEST_FIELDS
        check(not unexpected, min(unexpected, default="request"), "UNEXPECTED_REQUEST_FIELD")
        for field in sorted(_helpers.REQUEST_FIELDS):
            _helpers.present(request, field, field)
        check(request["year"] in YEARS, "year", "YEAR_NOT_ADMITTED")
        _check_ids(request)
        return _close(request)
    except _helpers.CloseIssue as error:
        return Issue(error.status, error.key, str(error)).result()
    except Issue as error:
        return error.result()
