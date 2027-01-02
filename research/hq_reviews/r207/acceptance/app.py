"""Условная заявка Nasdaq 21.06.2012 на одном из 72 сигналов"""

import argparse, json, sys
from r207 import feed
from r207.feed import require
from r207.results.sol_1.api import capacity
from r207.results.sol_2.api import ticket, report, render
from r207.results.sol_3.api import funding, covered
from r207.results.astra.api import loss


def early(p):
    t = ticket(p)
    u = funding(p)
    require(
        t["reserve_micros"] == u["reserve"]
        and t["sale_net_at_limit_micros"] == u["sale_receivable"]
        and t["shares"] == u["shares"],
        "размер и деньги",
    )
    return dict(order=t, cash=u)


def arrival(p, rows):
    data = early(p)
    c = feed.combine(p, rows)
    t = report(p, rows)
    u = covered(p, rows)
    k = capacity(c)
    require(
        all(t[x] == v for x, v in data["order"].items() if x != "stage"),
        "условия на сигнале",
    )
    require(
        all(u[x] == v for x, v in data["cash"].items() if x != "status"),
        "деньги до прихода",
    )
    for x in ("lo", "hi", "status"):
        require(t[x] == k[x] == u["book_" + x], "объем на снимке")
    for x in ("lo", "hi"):
        require(u[x] == min(t[x], u["affordable"]), "кассовое ограничение")
    return dict(order=t, cash=u, capacity=k)


def resolve(key, stage):
    p = feed.plans()[key]
    if stage == "signal":
        return early(p)
    rows = feed.arrivals()[p["signal_id"]]
    result = arrival(p, rows)
    if stage == "report":
        result["loss"] = loss(feed.combine(p, rows), feed.marks()[p["signal_id"]])
    return result


def display(result):
    t = result["order"]
    u = result["cash"]
    lines = ["Nasdaq 21.06.2012, условная заявка по снимкам", render(t)]
    if u["cash_limit"] is not None:
        lines.append(
            f"Если номинал задает и доступную кассу, при резервировании можно подать {u['affordable']} шт., снять {u['cash_cut']} шт."
        )
        if "capacity" in result:
            lines.append(
                f"С учетом кассы и глубины по трем задержкам остается от {u['lo']} до {u['hi']} шт."
            )
    elif t["side"] == "SELL":
        lines.append("Для продажи нужен запас акций. Выручка до расчета недоступна")
    if "loss" in result:
        a = result["loss"]
        lines.append("Бюджет исходной заявки через 30 минут без кассового сокращения")
        if a["safe_status"] == "NO_NEXT":
            lines.append("NO_NEXT - следующей отметки нет")
        else:
            lines.append(
                f"По защитной цене {a['safe_status']}, по контрольной {a['base_status']} (PASS - в пределах 10 б.п., FAIL - превышение хотя бы при одной задержке, UNKNOWN - недостаточно сведений)"
            )
    lines.append("Фактическое исполнение неизвестно")
    return "\n".join(lines)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "signal", help="Бумага-секунды_от_полуночи-сторона, например AMZN-36000-BUY"
    )
    cli.add_argument("mode", choices=feed.MODES)
    choice = cli.add_mutually_exclusive_group()
    choice.add_argument(
        "--arrival",
        action="store_true",
        help="Показать приход при задержках 0, 100 и 1000 мс",
    )
    choice.add_argument(
        "--report",
        action="store_true",
        help="Добавить оценку всего заказа через полчаса",
    )
    cli.add_argument("--json", action="store_true")
    args = cli.parse_args(argv)
    try:
        row = resolve(
            args.signal + "/" + args.mode,
            "report" if args.report else "arrival" if args.arrival else "signal",
        )
        print(json.dumps(row, ensure_ascii=False) if args.json else display(row))
        return 0
    except (ValueError, OSError, KeyError) as err:
        print(
            "Невозможно рассчитать заявку. Проверьте сигнал и исходные файлы",
            err,
            file=sys.stderr,
        )
        return 2
