"""Доступные действия неизменного пакета R166"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r166 import feed

FIELDS = ("n", "passed", "actions", "buys", "dates", "sales_only", "pending", "empty")


def actions(rows):
    """Счетчики двух допусков для пакета, рассчитанного под 100 б.п."""
    result = {
        b: {mode: {str(bp): dict.fromkeys(FIELDS, 0) for bp in feed.BPS}
            for mode in feed.MODES}
        for b in feed.BOOKS
    }
    dates = {}
    for row in rows:
        book = row["book"]
        packet = row["plans"][feed.PRIMARY]
        for bp in feed.BPS:
            target, limited = (
                not feed.failures(row, packet, mode, bp) for mode in feed.MODES
            )
            feed.require(not target or limited, "TARGET прошел без LIMIT")
            for mode, passed in zip(feed.MODES, (target, limited), strict=True):
                cell = result[book][mode][str(bp)]
                cell["n"] += 1
                if not passed:
                    continue
                cell["passed"] += 1
                cell["pending"] += packet["P2"] > 0
                if packet["action"]:
                    cell["actions"] += 1
                    cell["buys"] += packet["P"] > 0
                    cell["sales_only"] += packet["P"] == 0
                    dates.setdefault((book, mode, bp), set()).add(row["day"])
                else:
                    cell["empty"] += 1
    for (book, mode, bp), days in dates.items():
        result[book][mode][str(bp)]["dates"] = len(days)
    return result
