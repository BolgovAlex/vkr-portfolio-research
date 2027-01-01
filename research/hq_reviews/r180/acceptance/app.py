"""Демонстрация управления, архивного перехода и отдельного сравнения по S01"""

import argparse
from decimal import Decimal
from fractions import Fraction as Q
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r177.acceptance import app as simulation
from r179.acceptance import app as archive
from r180 import feed
from r180.results.astra.api import effect
from r180.results.sol_1.api import limits, risk
from r180.results.sol_2.api import path, point
from r180.results.sol_3.api import region, _terminal_shares
from r180.results.sol_4.api import holding, threshold


def classify(p):
    e = effect(p)
    g = limits(p)
    d = path(p)
    daily = d.pop("rows")
    area = region(p)
    if area["status"] == "UNKNOWN":
        price = dict(kind="UNKNOWN", reason=area["reason"], book=area["book"])
    else:
        price = threshold(p)
        feed.require(Q(price["full_usd"]) == Q(area["full_usd"]), "полный итог ISRG")
    terminal = d["terminal"]
    feed.require(
        Q(area["full_usd"]) == Q(terminal["nav_usd"]) == p.h.end.nav - p.m.end.nav,
        "полный итог",
    )
    feed.require(
        Q(area["cash_usd"]) == Q(terminal["cash_usd"]) == p.h.end.cash - p.m.end.cash,
        "расчетные деньги",
    )
    feed.require(len(daily) == d["dates"] == 503 and e["intervals"] == 24, "окно")
    if price["kind"] == "POINT":
        unit = Q(*price["price"]) / Q(price["mark_usd"])
        cut = area["cuts"]["c"]
        feed.require(
            cut["kind"] == ("POINT" if 0 <= unit <= 1 else "NONE"), "доступность порога"
        )
        if cut["kind"] == "POINT":
            feed.require(unit == Q(*cut["root"]), "граница оценки ISRG")
    return dict(
        pair=p.key, monthly=e, limits=g, comparison=d, terminal_values=area, isrg=price
    ), daily


def research():
    pairs = []
    journal = []
    for p in feed.cases():
        result, rows = classify(p)
        pairs.append(result)
        journal.extend(
            dict(
                pair=p.key,
                **{
                    k: x[k]
                    for k in (
                        "date",
                        "cash_usd",
                        "sales_usd",
                        "rights_usd",
                        "equity_usd",
                        "nav_usd",
                        "opposite",
                    )
                },
            )
            for x in rows
        )
    books = {}
    for key in feed.KEYS:
        b = feed.book(key)
        facts = risk(b)
        facts.pop("rows", None)
        _, reason = _terminal_shares(b)
        position = (
            holding(b) if reason is None else dict(status="UNKNOWN", reason=reason)
        )
        books[key] = dict(risk=facts, position=position, nav_usd=feed.fmt(b.end.nav, 6))
    return dict(
        scope="M03_R2_DEVELOPMENT",
        fee_bp=10,
        adaptive_var="UNKNOWN",
        independent_effect="NOT_EVALUATED",
        selected=None,
        books=books,
        pairs=pairs,
    ), journal


def account():
    with tempfile.TemporaryDirectory() as work:
        f = Path(work) / "account.json"
        s = simulation.feed.prev.first(80)
        simulation.save(f, s)
        restored = simulation.load(f)
        feed.require(restored == s, "перенос счета")
        decision = simulation.decision(restored, True, 0, "near")
        r = simulation.apply(decision, "joint", "half")
    return dict(scope="TEST", first=restored, plan=decision, account=r)


def example():
    s = archive.signal("B", "2020-04-30")
    r = archive.report(archive.feed.period("B", s["signal"]))
    feed.require(s["plan"] == r["plan"], "подача до исполнения")
    nxt = archive.signal("B", r["end"])
    holdings = {t["security"]: t["held"] for t in nxt["plan"]["rows"] if t["held"]}
    feed.require(holdings == r["positions_after_fills"], "перенос архивной позиции")
    return dict(
        scope="R67_MODEL", fee_bp=3, signal=s, report=r, next_positions=holdings
    )


def show_comparison(study):
    print("M03 R2   США   31.03.2017 - 01.04.2019   10 б.п. на сторону")
    print("H - исторический Келли, M - Марковиц с указанным коэффициентом")
    print("24 месячных интервала, эффект и парный интервал в лог б.п. за месяц")
    print("Пара      Эффект          95% интервал    Лимиты*   Вывод об эффекте")
    for item in study["pairs"]:
        e = item["monthly"]
        b = e["blocks"]["6"]
        label = {
            "EQUIVALENT": "практически равны",
            "UNDECIDED": "неопределенно",
            "CONTROL": "в пользу контроля",
            "H_THRESHOLD": "порог H достигнут",
        }[b["verdict"]]
        ok = "да" if item["limits"]["observed_ok"] else "нет"
        ci = f"[{Decimal(b['lower_bp']):+.3f}, {Decimal(b['upper_bp']):+.3f}]"
        print(
            f"{item['pair']:<7}{Decimal(e['monthly_bp']):+9.3f} {ci:>22}{ok:>9}    {label}".replace(
                ", ", " / "
            ).replace(".", ",")
        )
    print(
        "* Лимиты превышения просадки и оборота. Годовой VaR адаптивной политики неизвестен"
    )
    print("Данные разработки. Независимый эффект не оценен, контроль не выбран")
    print("Разность на последнем закрытии в USD")
    for item in study["pairs"]:
        v = item["terminal_values"]
        print(
            f"{item['pair']:<7} по NAV {archive.amount(v['full_usd']):>11}   по расчетным деньгам {archive.amount(v['cash_usd']):>12}"
        )


def show_demo(d):
    t = d["training"]
    r = t["account"]
    print("1   Учебный счет   Вымышленные прогнозы и подтверждения")
    print(
        "Первое закрытие сохранено и загружено заново. Выбор общей покупки по двум прогнозам"
    )
    print("Выпуск     Подано   Исполнено")
    for name, q, f in zip("JKLM", r["orders"], r["execution"]["filled"], strict=True):
        print(f"{name}          {q:6}    {f:8}")
    end = r["close"]
    print(
        f"После покупок ES95 учебного стресса {feed.fmt(100 * Q(r['post_trade']['es']), 4)}%"
    )
    print(
        f"Выплата I {simulation.usd(r['payments']['dividend_I'])} USD, затем продано {end['sold']} M"
    )
    print(
        f"На третьем закрытии NAV {simulation.usd(end['final']['nav'])}, расчетные деньги {simulation.usd(end['state']['cash'])}, ожидается {simulation.usd(sum(end['state']['due'].values()))} USD"
    )
    print(
        "\n2   Отдельный архив R67   30.04.2020   Келли с бустингом   3 б.п. на сторону"
    )
    a = d["archive"]
    p = a["signal"]["plan"]
    print(
        f"Из {archive.amount(p['cash_usd'])} USD зарезервировано {archive.amount(p['reserve_usd'])}, подач {p['submitted']}"
    )
    print("Выпуск            Было    Цель    Подано    Исполнено    На 29 мая")
    fills = {v["security"]: v["fill"] for v in a["report"]["execution"]["rows"]}
    for x in p["rows"]:
        k = x["security"]
        if k in ("CUSIP.110122108", "CUSIP.023135106"):
            print(
                f"{k:<17}{x['held']:5}{x['target']:8}{x['sent']:10}{fills[k]:13}{a['next_positions'][k]:13}"
            )
    print("Модельное исполнение. Пропущенная продажа оставила четыре акции на счете")
    print("\n3   Отдельное сравнение по условиям ВКР")
    show_comparison(d["study"])


def main():
    args = sys.argv[1:]
    if args and args[0] in ("account", "archive"):
        rev = "r177" if args[0] == "account" else "r179"
        entry = HERE.parents[1] / rev / "acceptance/app.py"
        raise SystemExit(
            subprocess.call([sys.executable, "-ISB", str(entry), *args[1:]])
        )
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="account --help для управления счетом, archive --help для отдельной книги R67",
    )
    parser.add_argument(
        "mode", nargs="?", choices=("demo", "study", "day"), default="demo"
    )
    parser.add_argument("control", nargs="?", choices=feed.CONTROLS)
    parser.add_argument("date", nargs="?")
    parser.add_argument("--json", action="store_true")
    x = parser.parse_args()
    if x.mode == "day":
        feed.require(x.control and x.date, "нужны контроль и дата")
        v = point(feed.pair(x.control), x.date)
        if not x.json:
            print(f"M03 R2, разработка   H-{x.control}   {x.date}   USD")
            print(
                "Разность по NAV",
                archive.amount(v["nav_usd"]),
                "  по расчетным деньгам",
                archive.amount(v["cash_usd"]),
            )
    else:
        feed.require(x.control is None, "для сравнения по дате используйте day")
        study, _ = research()
        if x.mode == "study":
            v = study
            if not x.json:
                show_comparison(v)
        else:
            v = dict(training=account(), archive=example(), study=study)
            if not x.json:
                show_demo(v)
    if x.json:
        print(json.dumps(v, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, ArithmeticError, TypeError):
        sys.exit("STOP - проверьте дату и комплект входов")
