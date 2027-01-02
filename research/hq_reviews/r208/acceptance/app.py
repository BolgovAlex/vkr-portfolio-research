"""Разница капиталов на сохраненном годовом счете США в целых акциях"""

import argparse, json, sys
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
from r208 import feed
from r208.feed import require
from r208.results.astra.api import attribution
from r208.results.sol_1.api import concentration
from r208.results.sol_2.api import daily, render
from r208.results.sol_3.api import ledger
from r208.results.sol_4.api import trading

WINDOW = {"all": feed.ALL, "early": feed.EARLY, "scenario": feed.LATE}
FACTORS = ("capital", "exposure", "selection")
AMOUNTS = ("movement", "gap", "fee", "earned", "net")


def session(c):
    d = daily(c)
    money = ledger(c)
    orders = trading(c)
    require(
        d["status"] == money["status"] == orders["status"] == "PASS", "состояние счета"
    )
    require(
        d["earned"] == money["earned"]
        and d["paid_net"] == money["paid"]
        and money["cash_end"] == c["cash"]
        and money["pending_end"] == c["pending"]
        and money["rights_end"] == c["rights"],
        "права и касса",
    )
    require(
        d["net"] == money["nav_change"]
        and d["fee"] == orders["fee"]
        and d["gap"] == orders["gap"],
        "исполнение и счет",
    )
    return d


def compare(pair, window):
    pairs = list(feed.matched(pair, window))
    rank = concentration(pairs)
    factors = {k: Fraction() for k in FACTORS}
    issues = defaultdict(lambda: dict.fromkeys(AMOUNTS, 0))
    day_rows = []
    for left, right in pairs:
        a, b = session(left), session(right)
        z = attribution(left, right)
        require(a["execution_day"] == b["execution_day"], "сессия")
        row = {
            "date": a["date"],
            "phase": a["phase"],
            "execution_day": a["execution_day"],
            "opening": a["start"] - b["start"],
            "closing": a["final"] - b["final"],
        }
        row.update({k: a[k] - b[k] for k in AMOUNTS})
        require(
            all(row[k] == z[k] for k in ("gap", "fee", "earned", "net"))
            and row["net"] == row["closing"] - row["opening"],
            "статьи",
        )
        require(not day_rows or day_rows[-1]["closing"] == row["opening"], "перенос")
        values = {k: Fraction(z[k]) for k in FACTORS}
        require(sum(values.values()) == row["movement"], "разложение движения")
        for k in FACTORS:
            factors[k] += values[k]
            row[k] = z[k]
        for sec in sorted(a["assets"].keys() | b["assets"].keys()):
            for k in AMOUNTS:
                issues[sec][k] += a["assets"].get(sec, {}).get(k, 0) - b["assets"].get(
                    sec, {}
                ).get(k, 0)
        day_rows.append(row)
    require(
        {k: v["net"] for k, v in issues.items()} == rank["by_issue"],
        "структура по бумагам",
    )
    out = dict(
        pair=pair,
        window=window,
        begin=pairs[0][0]["previous"],
        end=day_rows[-1]["date"],
        days=len(day_rows),
        opening=day_rows[0]["opening"],
        closing=day_rows[-1]["closing"],
    )
    for k in AMOUNTS:
        out[k] = sum(day[k] for day in day_rows)
        require(out[k] == sum(x[k] for x in issues.values()), k)
    out.update(
        {
            k + "_usd": format(
                Decimal(x.numerator) / Decimal(x.denominator) / feed.USD, ".6f"
            )
            for k, x in factors.items()
        }
    )
    out["before_cost"] = out["movement"] + out["earned"]
    out["execution_effect"] = -out["gap"] - out["fee"]
    out["on_execution_days"] = sum(d["net"] for d in day_rows if d["execution_day"])
    out["other_days"] = out["net"] - out["on_execution_days"]
    require(
        out["before_cost"] + out["execution_effect"]
        == out["closing"] - out["opening"]
        == out["net"]
        == rank["net"],
        "прирост",
    )
    out.update(
        {
            k: rank[k]
            for k in (
                "top",
                "top_amount",
                "residual",
                "minimum",
                "before_minimum",
                "removed_residual",
            )
        }
    )
    out["removed"] = " ".join(rank["removed"])
    return out, dict(sorted(issues.items())), day_rows


def money(micros):
    return f"{Decimal(micros) / feed.USD:+,.2f}".replace(",", " ").replace(".", ",")


def describe(z, assets, security=None):
    if security is not None:
        require(security in assets, "нет выпуска за период")
    lines = [
        f"США, модель R67. {z['pair']}, левая книга минус правая, USD",
        f"От закрытия {z['begin']} по {z['end']}, дневных переходов {z['days']}",
        f"Разница капиталов на входе {money(z['opening'])}, на выходе {money(z['closing'])}",
        f"Разница прироста за период {money(z['net'])}",
        "Вклады в эту разницу",
        f"  Начальный капитал {money(Decimal(z['capital_usd']) * feed.USD)}, доля акций {money(Decimal(z['exposure_usd']) * feed.USD)}, состав {money(Decimal(z['selection_usd']) * feed.USD)}",
        f"  Начисления {money(z['earned'])}, отклонение цены сделки от сигнала {money(-z['gap'])}, комиссия {money(-z['fee'])}",
        f"До учета цены сделки и комиссии {money(z['before_cost'])}, их суммарный вклад {money(z['execution_effect'])}",
        f"По датам исполнения {money(z['on_execution_days'])}, по остальным датам {money(z['other_days'])}",
    ]
    if z["top"] is not None:
        lines.append(
            f"Самый большой положительный вклад {z['top']} {money(z['top_amount'])}, без него {money(z['residual'])}"
        )
    lines.append(
        f"До потери исходного знака нужно вычесть вкладов по выпускам {z['minimum']}"
    )
    if security:
        x = assets[security]
        lines.append(
            f"{security} за период {money(x['net'])}. Движение {money(x['movement'])}, цена сделки {money(-x['gap'])}, комиссия {money(-x['fee'])}, начисления {money(x['earned'])}"
        )
    lines.append(
        "С 12.06.2020 есть сценарные данные. Разложение не воспроизводит сделки портфеля без выбранных бумаг"
    )
    return "\n".join(lines)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "key",
        choices=feed.PAIRS + feed.BOOKS,
        help="B - Келли с бустингом, H - исторический Келли, M - Марковиц",
    )
    cli.add_argument(
        "--window",
        choices=tuple(WINDOW),
        help="early по 11 июня, scenario с 12 июня, all за год",
    )
    cli.add_argument("--date", help="Закрытие одной книги в формате ГГГГ-ММ-ДД")
    cli.add_argument(
        "--issue", help="Выпуск для разбора разницы двух книг, например CUSIP.713448108"
    )
    cli.add_argument("--json", action="store_true")
    args = cli.parse_args(argv)
    try:
        if args.key in feed.BOOKS:
            if not args.date or args.window or args.issue:
                cli.error("Для одной книги нужна только дата --date")
            c = next(
                (x for x in feed.cases() if x["id"] == args.key + "/" + args.date), None
            )
            require(c is not None, "нет закрытия")
            result = session(c)
            msg = render(result) + "\nМодель R67, с 12.06.2020 есть сценарные данные"
        else:
            if args.date:
                cli.error("Для пары используйте --window")
            z, assets, _ = compare(args.key, WINDOW[args.window or "all"])
            msg = describe(z, assets, args.issue)
            result = dict(
                summary=z,
                assets={args.issue: assets[args.issue]} if args.issue else assets,
            )
        print(json.dumps(result, ensure_ascii=False) if args.json else msg)
        return 0
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError) as err:
        print("Невозможно объяснить разницу", err, file=sys.stderr)
        return 2
