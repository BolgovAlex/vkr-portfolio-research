"""Допуск всего списка покупок при неполном подтверждении продаж"""

from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r140 import feed as f
from r140.results.astra.api import extreme
from r140.results.sol_1.api import budget
from r140.results.sol_2.api import classify
from r140.results.sol_3.api import funding
from r140.results.sol_4.api import release


def check_packet(t, mode):
    amounts = t["amounts"]
    none = (0,) * len(amounts)
    single = {none[:i] + (1,) + none[i + 1 :] for i in range(len(none))}
    best = f.greedy(t, mode)
    allowed = set()
    for left in single | {none, amounts, best}:
        margin = extreme(t, left, mode)
        ok = f.permit(t, left, mode)
        f.check(margin["passed"] == ok, "Граница исполнения")
        if ok:
            allowed.add(left)
        if mode == "strict":
            evidence = tuple(q - x for q, x in zip(amounts, left, strict=True))
            response = release(t, evidence)
            orders = tuple((i, t["state"]["delta"][i]) for i in t["buy"])
            f.check(
                response
                == dict(status="RELEASE" if ok else "WAIT", buys=orders if ok else ()),
                "Подтверждения и покупки",
            )
    f.check({none, best} <= allowed, "Нулевая граница и достижимость")
    phase = "NOW" if amounts in allowed else ("PARTIAL" if single & allowed else "FULL")
    f.check(
        classify(t, mode) == dict(phase=phase, max_count=sum(best)), "Класс допуска"
    )
    money = funding(t, mode)
    cash = extreme(t, best, mode)["cash"]
    pending = (1 - f.SELL) * (t["state"]["e"] + f.value(t, amounts))
    f.check(
        money["cash"] == cash >= 0 and money["pending_max"] == pending,
        "Касса и выручка",
    )
    f.check(
        money["pending_min"] == pending - (1 - f.SELL) * f.value(t, best),
        "Продажи к расчету",
    )
    f.check(
        f.value(t, best) == money["lower"] <= money["upper"] <= money["open_value"],
        "Остаток продаж",
    )
    return phase, money["lower"] == money["upper"], cash > 0


def joint(data):
    limits = budget(HERE.parents[3])
    windows = {}
    for name in ("strict_window", "later"):
        windows[name] = dict(
            kinds=Counter(dict.fromkeys(("STOP", "EMPTY", "BUY", "SELL", "MIXED"), 0)),
            modes={mode: Counter(NOW=0, PARTIAL=0, FULL=0) for mode in f.MODES},
        )
    for t in f.walk(data):
        early = t["state"]["end"] <= f.STRICT_END
        w = windows["strict_window" if early else "later"]
        w["kinds"][t["kind"]] += 1
        if t["kind"] != "MIXED":
            continue
        for mode, stats in w["modes"].items():
            phase, sharp, positive = check_packet(t, mode)
            stats[phase] += 1
            if early:
                stats["sharp_value"] += int(sharp)
                stats["positive_cash"] += int(positive)
                if phase == "PARTIAL":
                    stats["buy_lines_partial"] += len(t["buy"])
    f.check(
        [sum(w["kinds"].values()) for w in windows.values()] == [107, 30], "Периоды"
    )
    return dict(
        windows=windows, wide_count=limits, execution="UNKNOWN", time_saved="UNKNOWN"
    )


if __name__ == "__main__":
    print(json.dumps(joint(Path(sys.argv[1])), indent=2, sort_keys=True))
