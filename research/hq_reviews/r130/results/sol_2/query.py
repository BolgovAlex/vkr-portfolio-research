"""Локальный запрос состава и целых количеств R130"""

import argparse
import json
import sys
from fractions import Fraction
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r130.results.sol_2.study import MODES, calendar, dated, feed, freeze, inspect_date


def request(root, day, *, after=False):
    if day not in feed.DAYS:
        raise ValueError(f"{day} вне дат сигнала")
    _, signal = next(dated(root, feed.signals, (day,)))
    if signal is None:
        raise ValueError(f"Недоступен сигнал {day}")
    decision = freeze(signal)
    result = {"decision": decision}
    if not after:
        return result

    index = feed.CALENDAR.index(day)
    end = feed.CALENDAR[index + 1]
    dates = (end,) if end == feed.END else (end, feed.CALENDAR[index + 2])
    next_decision = None
    if end != feed.END:
        _, next_signal = next(dated(root, feed.signals, (end,)))
        if next_signal is not None:
            next_decision = freeze(next_signal)
    frames = [frame for _, frame in dated(root, feed.accounts, dates)]
    result["after"] = inspect_date(
        day, decision, next_decision, frames[0], frames[1] if len(frames) == 2 else None, calendar(dates[-1]),
    )
    return result


def display(result):
    decision = result["decision"]
    modes = {}
    for mode in MODES:
        keys, weights = decision["selections"][mode], decision["weights"][mode]
        modes[mode] = {
            "selected": keys, "count": len(keys), "cash": 1 - sum(weights.values()),
            "status": "OK" if keys else "EMPTY",
        }
    reply = {
        "day": decision["view"]["day"], "source_members": sorted(decision["view"]["members"]),
        "scope": "SIGNAL", "modes": modes, "historical_availability": "UNKNOWN", "market_use": "STOP",
    }
    later = result.get("after")
    if later is None:
        return reply
    reply["scope"] = "ARCHIVE_AFTER_MONTH"
    reply["right_edge"] = later["header"]
    for mode, record in later["modes"].items():
        modes[mode]["after"] = {
            "frame_status": record["status"],
            "whole_share_threshold_usd": record["limit"],
            "budgets": {
                capital: b | {"quantities": {ticker: b["quantities"][ticker] for ticker in record["keys"]}}
                for capital, b in record["budgets"].items()
            },
            "price_reasons": {
                ticker: "OK" if record["entries"][ticker]["price"] is not None else record["entries"][ticker]["reason"]
                for ticker in record["keys"]
            },
            "old_holders": {
                ticker: {key: value for key, value in row.items() if key != "old_price"}
                | {"old_price_known": row["old_price"] is not None}
                for ticker, row in record["holders"].items()
            },
        }
    return reply


def _json(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError("Неизвестный тип для JSON")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("day")
    parser.add_argument("--after", action="store_true", help="Отдельная диагностика количеств и старых путей")
    args = parser.parse_args()
    try:
        value = display(request(args.data, args.day, after=args.after))
    except (OSError, ValueError):
        raise SystemExit("STOP - недоступен запрошенный сигнал или нарушены границы входа") from None
    print(json.dumps(value, ensure_ascii=False, indent=2, default=_json))
