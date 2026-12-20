"""Датированные выплаты на коротком календаре R20, с сохранением нулевых прав"""
from collections import defaultdict
from datetime import date
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from research.hq_reviews.r20.results.sol_2 import run as ledger


def events(directory, dates):
    data = ledger.read_table(directory, ledger.EVENTS, ledger.EVENT_KEY, ("amount_usd",))
    result = defaultdict(lambda: {ledger.ENTITLEMENT: [], ledger.PAYMENT: []})
    for key, (raw,) in sorted(data.items()):
        book, day, sid, kind, origin = key
        detail = dict(zip(ledger.EVENT_KEY, key))
        try:
            canonical = date.fromisoformat(day).isoformat()
        except ValueError as exc:
            raise ledger.Rejected("STOP", ledger.EVENTS, detail, "invalid_event_date") from exc
        ledger.require(book in ledger.BOOKS and canonical == day and
                       dates[0] < day <= dates[-1] and origin in dates[1:] and origin <= day,
                       ledger.EVENTS, detail, "outside_calendar_or_invalid_origin")
        ledger.require(kind == ledger.PAYMENT or (kind == ledger.ENTITLEMENT and origin == day),
                       ledger.EVENTS, detail, "invalid_kind_or_accrual_date")
        result[book, day][kind].append((detail, (sid, origin), raw))
    return result


def reconstruct(directory, evidence=None):
    dates = ledger.read_calendar(directory)
    trades = ledger.index_trades(directory)
    marks = ledger.index_marks(directory, dates)
    flows = events(directory, dates)
    calendar = sorted(set(dates) | {day for _, day in flows})
    accounts = {book: ledger.Account() for book in ledger.BOOKS}
    rows = []
    for day in calendar:
        for book, account in accounts.items():
            items = flows.get((book, day), {})
            for event in items.get(ledger.ENTITLEMENT, ()):
                detail, right, raw = event
                amount = ledger.exact(raw, ledger.EVENTS, detail, "amount_usd")
                if evidence is not None:
                    key = (book, day, right[0])
                    held, per_share = evidence[key]
                    ledger.require(account.held.get(right[0], 0) == held and amount == held * per_share,
                                   ledger.EVENTS, detail, "overnight_position_or_rate_mismatch")
                if amount == 0:
                    # Оставляем ключ до проверки суммы и однократности выплаты
                    account.claims[right] = ledger.ZERO
                else:
                    account.accrue([event])
            if day in dates:
                account.execute(trades.get((book, day), ()))
            # Порядок в торговый день сохранен, отдельный день выплаты не создает закрытие
            account.pay(items.get(ledger.PAYMENT, ()))
            if day in dates:
                rows.append(account.close(book, day, marks.get((book, day), {})))
    return rows
