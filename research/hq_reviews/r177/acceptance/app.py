"""Из первого закрытия в целые заявки и фактический для примера состав"""

import argparse
from decimal import Decimal
from fractions import Fraction
import json
from math import log1p, prod
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r177 import feed
from r177.results.astra.api import choose
from r177.results.sol_1.api import markowitz
from r177.results.sol_2.api import finish, reconcile
from r177.results.sol_3.api import payments
from r177.results.sol_4.api import transact
from r176.results.sol_2.api import save, load

LABELS = {
    "H": "Келли H",
    "B": "Келли B",
    "joint": "Согласие",
    "M": "Марковиц",
    "queue": "Очередь R176",
}


def loss(top, actual):
    return f"{10000 * log1p((top - actual) / actual) / 12:.6f}"


def metrics(ctx, qty, tops):
    pair = feed.grouped(qty)
    h, b = [prod(feed.wealth(ctx, pair, m)) for m in ("H", "B")]
    r = max(Fraction(tops[0], h), Fraction(tops[1], b))
    return dict(
        qty=qty,
        count=sum(qty),
        cost=sum(qty) * ctx.debit,
        loss_h_bp=loss(tops[0], h),
        loss_b_bp=loss(tops[1], b),
        ratio=r.as_integer_ratio(),
        passes=200 * r.numerator <= 201 * r.denominator,
    )


def decision(snapshot, early, bp, profile, benchmark=None):
    state, prices = feed.opening(snapshot, early)
    ctx = feed.context(state, prices, bp, profile)
    a = choose(ctx, benchmark)
    m = markowitz(ctx)
    feed.require(a["status"] != "EMPTY" and m["pair"] is not None, "EMPTY")
    feed.require(a["feasible"] == m["feasible"], "Общее множество")
    pairs = {
        "H": a["h"],
        "B": a["b"],
        "joint": a["q"],
        "M": m["pair"],
        "fixed": a["fixed"],
        "minimax": a["minimax"],
    }
    rows = {
        key: metrics(ctx, feed.split(ctx, pair), a["tops"])
        if pair is not None
        else None
        for key, pair in pairs.items()
    }
    rows["queue"] = metrics(ctx, feed.control(ctx), a["tops"])
    return dict(
        snapshot=snapshot,
        early=early,
        bp=bp,
        profile=profile,
        state=state,
        prices=prices,
        max_count=ctx.max_count,
        choice=a,
        markowitz=m,
        rows=rows,
    )


def apply(d, model, mode):
    feed.require(model in LABELS, "Способ выбора")
    entry = d["rows"][model]
    if entry is None:
        feed.require(
            model == "joint" and d["choice"]["status"] == "CONFLICT", "Решение"
        )
        status = "CONFLICT"
        qty = (0,) * 4
    else:
        qty = entry["qty"]
        status = "PLAN" if any(qty) else "HOLD"
    execution = transact(d["state"], d["prices"], d["bp"], qty, mode)
    after = payments(execution["state"], d["early"])
    result = finish(after["paid"])
    balance = reconcile(d["snapshot"], d["bp"], execution["filled"], result)
    risk = feed.prev.limits(execution["state"], d["prices"])
    return dict(
        model=model,
        mode=mode,
        status=status,
        orders=qty,
        execution=execution,
        post_trade=risk,
        payments=after,
        close=result,
        balance=balance,
    )


def usd(x):
    return f"{Decimal(x) / feed.UNIT:.6f}".rstrip("0").rstrip(".").replace(".", ",")


def render(d, r):
    state = d["state"]
    lines = [
        "Учебный портфель США. Вымышленные прогнозы и сделки, брокера нет",
        f"Куплено I {state['qty']['I']}, выручка {'до' if d['early'] else 'после'} покупок, наценка {d['bp']} б.п., прогнозы {d['profile']}",
        f"Касса {usd(state['cash'])} USD, к получению {usd(sum(state['due'].values()))} USD",
        f"Допустимых пар {d['choice']['feasible']}, в общем допуске {d['choice']['within']}",
        "",
        "Покупки до исполнения      J   K   L   M  Всего   Потеря H   Потеря B",
    ]
    for key, label in LABELS.items():
        row = d["rows"][key]
        if row is None:
            lines.append(f"{label:<24} CONFLICT - нет общей заявки")
            continue
        vector = "".join(f"{n:4}" for n in row["qty"])
        lines.append(
            f"{label:<23}{vector}{row['count']:7}{row['loss_h_bp']:>11}{row['loss_b_bp']:>11}".replace(
                ".", ","
            )
        )
    lines += [
        "Потеря - в логарифмических б.п. за месяц относительно лучшего пакета каждого прогноза",
        f"Предел для согласия {loss(201, 200).replace('.', ',')} б.п. по каждому прогнозу",
        "",
        f"Выбран способ «{LABELS[r['model']]}», статус {r['status']}",
    ]
    if r["status"] == "CONFLICT":
        lines.append(
            "Нет общей покупки в пределах допуска. Заявки не поданы, платежи продолжаются"
        )
    if r["status"] == "HOLD":
        lines.append("Допустимое решение - сохранить позиции без новых покупок")
    for item in r["execution"]["rows"]:
        lines.append(
            f"{item['name']}  подано {item['submitted']}, куплено {item['filled']}, комиссия {usd(item['fee'])} USD"
        )
    a = r["payments"]
    close = r["close"]
    final = close["state"]
    lines += [
        f"После покупок ES95 худшей смеси {float(Fraction(r['post_trade']['es']) * 100):.5f}%".replace(
            ".", ","
        ),
        f"Зачислено после покупок, USD - продажи {usd(a['sales_credit'])}, дивиденды A {usd(a['dividend_A'])}, I {usd(a['dividend_I'])}",
        f"Продано M {close['sold']} из 50, к получению {usd(sum(final['due'].values()))} USD",
        "Остатки акций - "
        + ", ".join(f"{s} {n}" for s, n in final["qty"].items() if n),
        f"Итоговый NAV {usd(close['final']['nav'])} USD, свободно {usd(final['cash'])} USD, все комиссии {usd(final['fees'])} USD",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="Сравнить покупки в одном учебном портфеле"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--filled-i",
        type=int,
        metavar="0..80",
        help="куплено I в первом месяце, по умолчанию 80",
    )
    group.add_argument("--load", type=Path, metavar="FILE", help="снимок R176/1")
    parser.add_argument(
        "--save", type=Path, metavar="FILE", help="сохранить только первый месяц"
    )
    parser.add_argument(
        "--credit", choices=["early", "late"], help="выручка до покупок или после"
    )
    parser.add_argument("--bps", type=int, choices=(0, 100), help="наценка к цене J-M")
    parser.add_argument(
        "--profile", choices=feed.FORECASTS, help="два прогноза, по умолчанию near"
    )
    parser.add_argument("--model", choices=LABELS, help="по умолчанию joint")
    parser.add_argument(
        "--mode",
        choices=feed.MODES,
        help="полная, половина или отказ по первой покупке",
    )
    parser.add_argument("--json", action="store_true", help="полный журнал расчета")
    args = parser.parse_args()
    if args.save and any(
        x is not None
        for x in (args.load, args.credit, args.bps, args.profile, args.model, args.mode)
    ):
        parser.error("Сохранение первого месяца принимает только исполнение I")
    snapshot = (
        load(args.load)
        if args.load
        else feed.prev.first(80 if args.filled_i is None else args.filled_i)
    )
    if args.save:
        save(args.save, snapshot)
        print(
            json.dumps(snapshot, ensure_ascii=False)
            if args.json
            else "Сохранено первое закрытие в формате R176/1"
        )
        return
    d = decision(snapshot, args.credit != "late", args.bps or 0, args.profile or "near")
    r = apply(d, args.model or "joint", args.mode or "full")
    print(
        json.dumps(dict(plan=d, account=r), ensure_ascii=False)
        if args.json
        else render(d, r)
    )


if __name__ == "__main__":
    try:
        main()
    except FileExistsError:
        sys.exit("STOP - файл уже существует")
    except OSError:
        sys.exit("STOP - ошибка сохранения")
    except (ValueError, KeyError) as error:
        sys.exit(f"STOP - {error}")
