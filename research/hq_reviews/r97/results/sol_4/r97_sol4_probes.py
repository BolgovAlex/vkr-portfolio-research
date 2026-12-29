"""Изолированные вымышленные пробы, без продолжения счета"""

import csv
from pathlib import Path

from r97_sol4_prices import CENT_MICRO

SYN = "CUSIP.ZZ0000004"
START = 100_000 * 1_000_000
CALENDAR = Path("research/hq_reviews/r82/shared/calendar.csv")


def calendar(root: Path, year: str = "2019") -> list[dict[str, str]]:
    with (root / CALENDAR).open(newline="", encoding="utf-8") as file:
        return [r for r in csv.DictReader(file) if r["year"] == year]


def request(sessions: list[dict], side: str, close: int, limit: int, model: str = "H", qty: int = 10) -> dict:
    opening = side == "BUY"
    date, signal = ("2019-01-02", "2018-12-31") if opening else ("2019-02-01", "2019-01-31")
    held = 0 if opening else qty
    marks = {SYN: 1000} if held else {}
    account = {
        "model": model, "date": signal, "stock": {SYN: held} if held else {},
        "cash_micro": START - held * 1000 * CENT_MICRO, "nav_micro": START,
        "marks_cents": marks, "unsettled": [], "rights": [],
    }
    orders = [{"security_id": SYN, "held": held, "change": qty if opening else -qty, "limit_cents": limit,
               "required_exit": not opening}] if side != "HOLD" else []
    return {
        "op": "close", "year": "2019", "model": model, "date": date, "signal": signal, "synthetic": True,
        "calendar": sessions, "account": account, "orders": orders, "prices_cents": {SYN: close},
    }


def snapshot(model: str, mark: int, price: int, limit: int, amount: int, filled: int) -> dict:
    """Ручные записи одного учебного закрытия с одной заявкой покупки"""

    day, signal = "2019-01-02", "2018-12-31"
    key = {"date": day, "signal": signal, "security_id": SYN}
    fee, gross = 3 * filled * price, filled * price * CENT_MICRO
    slip = filled * (price - mark) * CENT_MICRO
    return {
        "year": "2019", "model": model, "synthetic": True, "through": day,
        "daily": [{"date": day, "signal": signal, "fees_micro": fee, "gross_micro": gross, "slip_micro": slip,
                   "earned_micro": 0, "paid_micro": 0, "rights_micro": 0, "sales_micro": 0, "price_move_micro": 0,
                   "cash_micro": START - gross - fee, "stocks_micro": filled * mark * CENT_MICRO,
                   "nav_micro": START - slip - fee}],
        "lots": [{**key, "mark_cents": mark, "nav_micro": START, "capital": "1", "held": 0, "target": amount,
                  "desired": amount, "submitted": amount, "filled": filled, "forced": 0}],
        "orders": [{**key, "order_change": amount, "filled": filled, "limit_cents": limit, "close_cents": mark,
                    "price_cents": price, "fee_micro": fee}],
        "claims": [],
    }
