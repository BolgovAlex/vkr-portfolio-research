"""Запрос состояния на сигнале и отдельная архивная диагностика S04"""

import argparse
import json
import sys
from fractions import Fraction
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CAPITAL
from study import account_totals, account_view, calendar_index, decimal_text, feed, freeze, signal_totals


def request(root, day, *, after=False):
    """Вернуть исходный отбор в памяти до доступа к более позднему кадру"""
    if day not in feed.DAYS:
        raise ValueError(f"{day} вне 300 дат сигнала")
    signals = list(feed.signals(root, first=day, through=day))
    if len(signals) != 1 or signals[0]["day"] != day:
        raise ValueError(f"Нет единственного среза на {day}")
    decision = freeze(signals[0])
    result = {"decision": decision}
    if not after:
        return result

    position = feed.CALENDAR.index(day)
    end = feed.CALENDAR[position + 1]
    through = end if end == feed.END else feed.CALENDAR[position + 2]
    frames = list(feed.accounts(root, first=end, through=through))
    expected = 1 if end == feed.END else 2
    if len(frames) != expected:
        raise ValueError(f"Не хватает кадров для заданного правого края {end}")
    result["after"] = account_view(
        decision, frames[0], frames[1] if expected == 2 else None, calendar_index(through),
    )
    return result


def display(result):
    decision, later = result["decision"], result.get("after")
    totals = signal_totals(decision)
    rows = {}
    for ticker, member in sorted(decision["view"]["members"].items()):
        row = {
            "observed": member["observed"],
            "core": member["core"], "full": member["full"],
            "permno_available": member["permno"] is not None, "cusip_available": member["cusip"] is not None,
            "reason": member["reason"], "identity_reason": member["identity_reason"],
            "missing_fields": member["missing_fields"],
        }
        if later is not None:
            limit = later["limits"][ticker]
            holder = later["holders"].get(ticker)
            row.update(
                conditional_price_available=limit["price"] is not None,
                quantity_limit=limit["quantity"], lot_reason=limit["reason"],
                old_path_priced=None if holder is None else holder["old_path_priced"],
                old_units_known=None if holder is None else holder["old_units"] is not None,
                old_holding_state=None if holder is None else holder["state"],
                transfer_quantity_ok=None if holder is None else holder["quantity_ok"],
                transfer_value_ok=None if holder is None else holder["value_ok"],
                holder_reason=None if holder is None else holder["reason"],
            )
        rows[ticker] = row
    report = {
        "mode": "SIGNAL" if later is None else "ARCHIVE_AFTER_MONTH",
        "signal": {
            **totals,
            "core_budget_usd": decimal_text(totals["target_weight"] * CAPITAL, 2),
            "unassigned_budget_usd": decimal_text(totals["cash_weight"] * CAPITAL, 2),
        },
        "members": rows,
        "historical_availability": "UNKNOWN",
        "market_use": "STOP",
    }
    if later is not None:
        report["after"] = {
            **account_totals(decision, later),
            "rights_and_cash_receipt": "UNKNOWN",
            "delivery": "UNKNOWN",
        }
    return report


def json_fraction(value):
    if isinstance(value, Fraction):
        return decimal_text(value)
    raise TypeError("Неизвестный тип для JSON")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("day")
    parser.add_argument("--after", action="store_true", help="Отдельно показать оценки и стык после сигнала")
    args = parser.parse_args()
    try:
        result = display(request(args.data, args.day, after=args.after))
    except OSError:
        raise SystemExit("STOP - нет доступа к подготовленным блокам") from None
    except ValueError as error:
        raise SystemExit(f"STOP - {error}") from None
    print(json.dumps(result, ensure_ascii=False, indent=2, default=json_fraction))


if __name__ == "__main__":
    main()
