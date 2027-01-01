"""Две цены на сигнале и ретроспективный максимум при 25 б.п. от капитала"""

from decimal import Decimal
import argparse, json, sys
from r206 import feed
from r206.results.sol_2.api import ticket, report, render
from r206.results.sol_3.api import cash


def decision(p):
    row = ticket(p)
    check = cash(p)
    for name, prefix in (("equal", ""), ("common", "common_")):
        v = check[name]
        feed.require(
            all(row[prefix + k] == v[k] for k in ("worst", "reserve", "slack")),
            "резерв и расход",
        )
        feed.require(
            v["reserve"] + v["slack"] == p["reserve"] + p["slack"]
            and v["slack"] >= 0
            and 0 <= v["worst"] <= p["budget"],
            "обеспечение",
        )
    return row


def close(p, r, plan):
    from r206.results.astra.api import optimum

    c = feed.combine(p, r)
    z = report(p, r)
    feed.require(
        z["id"] == plan["id"] and z["orders"].keys() == plan["orders"].keys(), "решение"
    )
    for k, o in plan["orders"].items():
        feed.require(
            all(z["orders"][k][f] == v for f, v in o.items()), "изменение плана"
        )
    best = optimum(c)
    feed.require(
        z["weight"] == best["weight"]
        and max(z["compatible"], z["common_compatible"]) <= best["compatible"],
        "верхняя граница",
    )
    z["with_known_prices"] = {
        k: best[k] for k in ("weight", "compatible", "share", "used")
    }
    z["counts"] = dict(
        common_count=sum(o["common_compatible"] is True for o in z["orders"].values()),
        equal_count=sum(o["compatible"] is True for o in z["orders"].values()),
        maximum_count=len(best["selected"]),
    )
    return z


def allocate(key, after=False):
    p = feed.plans().get(key)
    feed.require(p is not None, "нет такого решения в архиве")
    row = decision(p)
    return close(p, feed.replies()[key], row) if after else row


def usd(x):
    return f"{Decimal(x) / feed.USD:,.2f}".replace(",", " ").replace(".", ",")


def text(row, issue=None):
    feed.require(issue is None or issue in row["orders"], "выпуск не подавался")
    lines = [
        render(row, issue)
        .replace("при R205", "при общем проценте")
        .replace("R205", "Общий процент")
        .replace("Приобретено", "Дополнительно совместимы")
        .replace("потеряно", "исключены")
    ]
    if row["stage"] == "EXECUTION":
        n = row["counts"]
        a = row["with_known_prices"]
        lines.append(f"Совместимые строки из {row['fills']} исполнений всего пакета")
        lines.append(
            f"Общий процент - {n['common_count']} на {usd(row['common_compatible'])} USD, равные суммы - {n['equal_count']} на {usd(row['compatible'])} USD"
        )
        lines.append(
            f"При известных ценах {n['maximum_count']} строк дают максимальный оборот {usd(a['compatible'])} из {usd(a['weight'])} USD"
        )
        lines.append(
            "Это верхняя граница по архиву. Объем исполнения при других лимитах неизвестен"
        )
    else:
        lines.append(
            "Ценовые отклонения и комиссия 3 б.п. Возможная переоценка остатка в бюджет не входит"
        )
    return "\n".join(lines)


def main(args):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("model", choices=feed.BOOKS)
    p.add_argument("date", metavar="ГГГГ-ММ-ДД")
    p.add_argument("--issue", metavar="CUSIP.КОД")
    p.add_argument(
        "--report",
        action="store_true",
        help="Открыть архивный ответ и границу при полном знании цен",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Цены в центах, суммы в миллионных долях USD",
    )
    opt = p.parse_args(args)
    try:
        row = allocate(opt.model + "/" + opt.date, opt.report)
        body = text(row, opt.issue)
        if opt.issue:
            row["orders"] = {opt.issue: row["orders"][opt.issue]}
        print(json.dumps(row, ensure_ascii=False, indent=2) if opt.json else body)
    except (ValueError, TypeError, OSError, KeyError) as e:
        print(f"Расчет остановлен - {e}", file=sys.stderr)
        return 2
    return 0
