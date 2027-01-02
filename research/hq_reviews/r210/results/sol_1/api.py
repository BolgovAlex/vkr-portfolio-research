"""Целые акции, необходимые для высвобождения покупочного резерва"""

from datetime import date
from decimal import Decimal
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r210 import feed


def release(c, bp):
    """Минимум снятых единиц на одном сигнале, в миллионных USD"""
    feed.require(type(bp) is int and bp in feed.LEVELS, "ставка")
    stress = (c.get("stress") or {}).get(str(bp)) or {}
    deficit = stress.get("deficit")
    result = dict(
        status="UNKNOWN", deficit=deficit, minimum=None, released=None,
        remaining=None, quantities={}, max_one=None,
    )
    if deficit is None:
        return result
    feed.require(type(deficit) is int and deficit >= 0, "дефицит")
    if stress.get("remaining") is not None:
        remaining = stress["remaining"]
        feed.require(type(remaining) is int and deficit == max(0, -remaining), "остаток")
    if not deficit:
        result.update(status="OK", minimum=0, released=0, remaining=0)

    orders = c.get("buys")
    if orders is None:
        return result
    ranked = []
    for key, order in orders.items():
        sent = order.get("sent")
        if sent is None:
            return result
        feed.require(type(sent) is int and sent >= 0, "количество")
        if not sent:
            continue
        limit = order.get("limit")
        if limit is None:
            return result
        feed.require(type(limit) is int and limit > 0, "цена лимита")
        ranked.append((feed.reserve_per_share(order), key, sent))

    reserve = sum(unit * sent for unit, _, sent in ranked)
    if c.get("reserve") is not None:
        feed.require(type(c["reserve"]) is int and c["reserve"] == reserve, "резерв")
    if ranked:
        result["max_one"] = max(unit for unit, _, _ in ranked)
    if not deficit:
        return result

    released = 0
    quantities = {}
    for unit, key, sent in sorted(ranked, key=lambda row: (-row[0], row[1])):
        need = (deficit - released + unit - 1) // unit
        take = min(sent, need)
        quantities[key] = take
        released += take * unit
        if released >= deficit:
            break

    if released >= deficit:
        result.update(status="CUT", minimum=sum(quantities.values()))
    else:
        result["status"] = "INSUFFICIENT"
    return dict(result, released=released, remaining=released - deficit, quantities=quantities)


def _mean_count(c, deficit):
    shares = sum(order["sent"] for order in c["buys"].values())
    reserve = c["reserve"]
    if not shares or not reserve:
        return None
    return (deficit * shares + reserve - 1) // reserve


def _usd(amount):
    if amount is None:
        return "UNKNOWN"
    return format(Decimal(amount) / feed.USD, ".2f").replace(".", ",")


def _count(value):
    return "нет оценки" if value is None else str(value)


def _panel(primary, b_count):
    rows = []
    for row in primary:
        rows.append([
            date.fromisoformat(row["signal"]).strftime("%d.%m.%Y"),
            _usd(row["deficit"]), _usd(row["max_one"]),
            "недостижимо" if row["status"] == "INSUFFICIENT" else _count(row["minimum"]),
            _usd(row["released"]), _count(row["by_mean"]),
        ])
    one = sum(row["minimum"] == 1 for row in primary)
    answer = f"В 2020 году для {one} из {len(primary)} сигналов B с дефицитом хватает одной акции"
    largest = max((row for row in primary if (row["minimum"] or 0) > 1),
                  key=lambda row: row["deficit"], default=None)
    if largest is not None:
        day = date.fromisoformat(largest["signal"]).strftime("%d.%m.%Y")
        answer += (f". На {day} минимум {largest['minimum']} акции "
                   f"при дефиците {_usd(largest['deficit'])} USD")
    return dict(
        title="Сколько акций покрывают кассовый дефицит",
        answer=answer,
        columns=[
            "Сигнал B", "Дефицит, USD", "Максимум за акцию, USD",
            "Минимум, акций", "Высвобождается, USD", "По среднему, акций",
        ],
        rows=rows,
        note=(
            f"Стресс 10 б.п. от цены сделки. Дефицит на {len(primary)} из {b_count} сигналов B "
            "среди 36 сигналов R67. Среднее взвешено по поданным покупкам с комиссией. "
            "Даты считаются отдельно. С 12.06 часть исполнений сценарная"
        ),
    )


def study():
    packets = feed.packets()
    cases, levels, primary = {}, {}, []
    for bp in feed.LEVELS:
        level = dict.fromkeys(("OK", "CUT", "INSUFFICIENT", "UNKNOWN"), 0)
        level.update(one_share=0, multiple_shares=0, insufficient_no_buys=0, mean_overstates=0)
        for c in packets:
            answer = release(c, bp)
            cases[f'{c["id"]}/{bp}'] = answer
            status = answer["status"]
            level[status] += 1
            by_mean = None
            if status == "CUT":
                minimum = answer["minimum"]
                level["one_share" if minimum == 1 else "multiple_shares"] += 1
                by_mean = _mean_count(c, answer["deficit"])
                level["mean_overstates"] += by_mean > minimum
            elif status == "INSUFFICIENT":
                level["insufficient_no_buys"] += answer["max_one"] is None
                by_mean = _mean_count(c, answer["deficit"])

            if bp == 10 and c["book"] == "B" and answer["deficit"]:
                primary.append(dict(
                    signal=c["signal"], status=status, deficit=answer["deficit"],
                    max_one=answer["max_one"], minimum=answer["minimum"],
                    released=answer["released"], by_mean=by_mean,
                ))
        levels[str(bp)] = level

    b_count = sum(c["book"] == "B" for c in packets)
    primary.sort(key=lambda row: row["signal"])
    at_ten = levels["10"]
    verdict = "SUPPORTED"
    if at_ten["multiple_shares"] or at_ten["INSUFFICIENT"]:
        verdict = "REJECTED"
    elif at_ten["UNKNOWN"]:
        verdict = "UNKNOWN"
    summary = dict(
        packets=len(packets), levels=levels,
        first_deficit_bp=next((
            bp for bp in feed.LEVELS
            if levels[str(bp)]["CUT"] or levels[str(bp)]["INSUFFICIENT"]
        ), None),
        first_one_share_failure_bp=next((
            bp for bp in feed.LEVELS
            if levels[str(bp)]["multiple_shares"] or levels[str(bp)]["INSUFFICIENT"]
        ), None),
        first_insufficient_bp=next((
            bp for bp in feed.LEVELS if levels[str(bp)]["INSUFFICIENT"]
        ), None),
        primary=dict(book="B", bp=10, packets=b_count, verdict=verdict, rows=primary),
    )
    return dict(cases=cases, summary=summary, panel=_panel(primary, b_count))
