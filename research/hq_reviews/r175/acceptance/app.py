"""Три месяца на одном вымышленном счете"""

import argparse
from decimal import Decimal
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r175 import feed
from r175.results.astra.api import measure
from r175.results.sol_1.api import submit
from r175.results.sol_2.api import book, nav, render
from r175.results.sol_3.api import post
from r175.results.sol_4.api import execute


def replay(k, early, bp):
    return feed.replay(
        k,
        early,
        bp,
        submit=submit,
        execute=execute,
        post=post,
        book=book,
        nav=nav,
        measure=measure,
    )


def usd(micro):
    return f"{Decimal(micro) / feed.UNIT:.6f}".rstrip("0").rstrip(".").replace(".", ",")


def percent(risk):
    return f"{float(100 * risk):.4f}%".replace(".", ",")


def overview(case, trail):
    k, early, bp = case
    by_id = {r["label"]: r for r in trail}
    buy, sale = by_id["buy_M"], by_id["sale_M"]
    cash = by_id["buy_I"]["state"]["cash"]
    if early:
        cash = by_id["pay_sale_C"]["state"]["cash"]
    state = trail[-1]["state"]
    warning = [
        name
        for key, name in (("tail", "ES95"), ("stock", "акции"), ("issue", "выпуск"))
        if buy["flags"][key]
    ]
    return "\n".join(
        [
            f"I исполнено {k}/80, выручка {'до' if early else 'после'} покупок, наценка {bp} б.п.",
            f"  Доступно перед J {usd(cash)} USD, куплено M {buy['fill']['qty']}/79, затем продано M {-sale['fill']['qty']}/50",
            f"  После покупки M месячный ES95 худшей смеси {percent(buy['risk']['ROBUST'])}, превышения - {', '.join(warning) or 'нет'}",
            f"  Итоговый NAV {usd(trail[-1]['nav'])} USD, свободно {usd(state['cash'])}, к получению {usd(sum(state['due'].values()))}, комиссий {usd(state['fees'])} USD",
        ]
    )


def main():
    parser = argparse.ArgumentParser(
        description="Сравнить четыре учебных счета или показать выбранное исполнение I"
    )
    parser.add_argument(
        "--filled-i", type=int, metavar="0..80", help="сколько акций I куплено"
    )
    parser.add_argument(
        "--credit",
        choices=("early", "late"),
        help="зачисление продаж до покупок или после",
    )
    parser.add_argument(
        "--bps",
        type=int,
        choices=feed.BPS,
        default=0,
        help="наценка покупок J-M в б.п.",
    )
    parser.add_argument("--details", action="store_true", help="показать все проводки")
    args = parser.parse_args()
    ks = (40, 80) if args.filled_i is None else (args.filled_i,)
    times = (True, False) if not args.credit else (args.credit == "early",)
    print(
        "Учебный портфель, три месяца. Вымышленные акции и цены, отправки заявок брокеру нет"
    )
    print("Пороги оповещения - ES95 5%, акции 80%, выпуск 10% от NAV")
    for k in ks:
        for early in times:
            case = k, early, args.bps
            trail = replay(*case)
            print()
            print(overview(case, trail))
            if args.details:
                print(render(trail))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError) as error:
        sys.exit(f"STOP - {error}")
