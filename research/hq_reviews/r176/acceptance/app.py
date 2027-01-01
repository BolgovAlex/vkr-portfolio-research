"""Сохранение первого закрытия и исполнение следующих заявок на счете TEST"""

import argparse
from pathlib import Path
import sys
import json
from fractions import Fraction
from decimal import Decimal

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r176 import feed
from r176.results.astra.api import cap
from r176.results.sol_1.api import plan
from r176.results.sol_2.api import load, save
from r176.results.sol_3.api import settle
from r176.results.sol_4.api import confirm


def run(snapshot, early, bp, strict=True, reported_m=None):
    return feed.resume(
        snapshot,
        early,
        bp,
        strict,
        cap=cap,
        plan=plan,
        settle=settle,
        confirm=confirm,
        reported_m=reported_m,
    )


def usd(x):
    return f"{Decimal(x) / feed.UNIT:.6f}".rstrip("0").rstrip(".").replace(".", ",")


def es(flags):
    value = float(Fraction(flags["es"]) * 100)
    return f"{value:.5f}%".replace(".", ",") + (" выше 5%" if flags["tail"] else "")


def balance(state):
    return f"свободно {usd(state['cash'])} USD, к получению {usd(sum(state['due'].values()))} USD"


def explain(row):
    d = row["decision"]
    if d["size"] == row["order"]["qty"]:
        return "весь запрос"
    if "risk" not in d:
        return "касса"
    names = {
        "cash": "касса",
        "risk": "ES95",
        "stock": "доля акций",
        "issue": "доля выпуска",
    }
    return ", ".join(label for key, label in names.items() if d[key] == d["size"])


def show(result):
    print("Перед J - " + balance(result["buys"][0]["before"]))
    for row in result["buys"]:
        intent, d = row["order"], row["decision"]
        print(
            f"{intent['name']}  запрос {intent['qty']}, подача {d['size']} ({explain(row)}), куплено {row['filled']}, отменено {d['size'] - row['filled']}, ES95 {es(row['limits'])}"
        )
        if d["size"] < intent["qty"] and "risk" in d:
            print(
                f"   В пределах запроса по деньгам {d['cash']}, по доле акций {d['stock']}, по выпуску {d['issue']}, по риску {d['risk']}"
            )
    print("Второе закрытие - " + balance(result["second"]["state"]))
    print("После переоценки до продажи - ES95 " + es(result["repriced"]))
    s = result["third"]["state"]
    print(f"Продано M {result['sold']} из 50, остаток {s['qty']['M']}")
    print("Третье закрытие - " + balance(s))
    print(
        f"Итоговый NAV {usd(result['third']['limits']['nav'])} USD, все комиссии {usd(s['fees'])} USD, месячный ES95 {es(result['third']['limits'])}"
    )


def main():
    parser = argparse.ArgumentParser(
        description="Сохранить первый месяц счета TEST или пройти два следующих месяца"
    )
    start = parser.add_mutually_exclusive_group()
    start.add_argument(
        "--filled-i",
        type=int,
        metavar="0..80",
        help="куплено I в первом месяце, по умолчанию 80",
    )
    start.add_argument(
        "--load", type=Path, metavar="FILE", help="снимок первого закрытия"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--save",
        type=Path,
        metavar="FILE",
        help="сохранить только первое закрытие в новый файл",
    )
    mode.add_argument(
        "--compare",
        action="store_true",
        help="добавить прежнюю подачу по кассе с полным исполнением",
    )
    parser.add_argument(
        "--credit",
        choices=["early", "late"],
        help="зачисление продаж, по умолчанию до покупок",
    )
    parser.add_argument(
        "--bps",
        type=int,
        choices=feed.BPS,
        help="наценка покупок в б.п., по умолчанию 0",
    )
    parser.add_argument(
        "--filled-m",
        type=int,
        metavar="N",
        help="подтвердить только N акций M, иначе вся подача",
    )
    parser.add_argument(
        "--json", action="store_true", help="вывести журнал в миллионных USD"
    )
    args = parser.parse_args()
    if args.save and (
        args.load or args.credit or args.bps is not None or args.filled_m is not None
    ):
        parser.error("Сохранение принимает только первое исполнение I")
    if args.compare and args.filled_m is not None:
        parser.error("Для сравнения нужно полное исполнение обеих подач")
    snap = (
        load(args.load)
        if args.load
        else feed.first(80 if args.filled_i is None else args.filled_i)
    )
    k = snap["state"]["qty"]["I"]
    first = f"Первый месяц - куплено I {k} из 80, " + balance(snap["state"])
    if args.save:
        save(args.save, snap)
        print(
            json.dumps(snap, ensure_ascii=False)
            if args.json
            else "Учебный счет сохранен. " + first
        )
        return
    early = args.credit != "late"
    bp = args.bps or 0
    data = {
        "snapshot": snap,
        "early": early,
        "bp": bp,
        "strict": run(snap, early, bp, reported_m=args.filled_m),
    }
    if args.compare:
        data["cash"] = run(snap, early, bp, strict=False)
    if args.json:
        print(json.dumps(data, ensure_ascii=False))
        return
    print("Учебный портфель, вымышленные акции. Без отправки брокеру")
    print(first)
    print(f"Выручка {'до' if early else 'после'} покупок J-M, наценка {bp} б.п.")
    print("\nС ограничением риска")
    show(data["strict"])
    if args.compare:
        print("\nКонтроль по кассе, без ограничения риска")
        show(data["cash"])


if __name__ == "__main__":
    try:
        main()
    except FileExistsError:
        sys.exit("STOP - файл уже существует")
    except OSError:
        sys.exit("STOP - не удалось записать снимок")
    except (ValueError, KeyError) as error:
        sys.exit(f"STOP - {error}")
