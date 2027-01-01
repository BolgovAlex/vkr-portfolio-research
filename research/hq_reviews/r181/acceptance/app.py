"""Сопоставимость исторических решений США на одном календаре"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r181 import feed
from r181.results.astra.api import admission
from r181.results.sol_1.api import allocation
from r181.results.sol_2.api import transition
from r181.results.sol_3.api import rights
from r181.results.sol_4.api import entry


def signal(s, g):
    a = admission(s)
    size = allocation(s, g)
    feed.require(
        a["ready"] is s["ready"]
        and a["reason"] == s["reason"]
        and size["all_active"] is a["ready"],
        "Общий допуск",
    )
    return dict(
        day=s["day"],
        group=g,
        **a,
        strict_in=size["all_strict"],
        targets=size["total"],
        by_book=size["positive"],
        intersection=size["intersection"],
        union=size["union"],
    )


def month(r, g):
    s = signal(r["signal"], g)
    t = transition(r, g)
    e = entry(r, g)
    c = rights(r, g)
    feed.require(
        s["strict_in"] == t["strict_in"]
        and e["covered"] == c["covered"] == r["nominal"],
        "Группа и охват",
    )
    detail = None
    if r["nominal"]:
        detail = {b: r["after"][b]["lots"] for b in g}
        feed.require(
            all(detail[b]["targets"] == s["by_book"][b] for b in g), "Количество целей"
        )
        feed.require(
            len({v["entry_session"] for v in detail.values()}) == 1
            and len({v["common_session"] for v in detail.values()}) == 1,
            "Разные сессии",
        )
        feed.require(
            e["passed"] == (e["priced"] and e["no_zero"] and e["transfer"]),
            "Условия для лотов",
        )
    return dict(
        signal=s,
        end=r["end"],
        phase=t,
        entry=e,
        rights=c,
        lots=detail,
        continuous_shares="STOP",
        execution="UNKNOWN",
        spendable="UNKNOWN",
    )


def calendar_row(r, g):
    v = month(r, g)
    s = v["signal"]
    lots = v["lots"]
    e = v["entry"]
    c = v["rights"]

    def total(k):
        return sum(x[k] for x in lots.values()) if lots is not None else None

    return dict(
        group=g,
        day=s["day"],
        end=v["end"],
        ready=s["ready"],
        reason=s["reason"],
        targets=s["targets"],
        common_min=s["intersection"][0],
        common_max=s["intersection"][1],
        **v["phase"],
        **e,
        **{k: x for k, x in c.items() if k != "covered"},
        positive=total("positive"),
        zero=total("zero"),
        missing=total("missing"),
        censored=total("censored"),
        transfer_unknown=total("transfer_unknown"),
        joint=e["passed"] and c["clear"],
    )


def steps(rows, base, fields):
    pool = [r for r in rows if all(r[x] for x in base)]
    n = len(pool)
    result = []
    for field in ("base", *fields):
        prev = len(pool)
        if field != "base":
            pool = [r for r in pool if r[field]]
        info = feed.profile(rows, [r["day"] for r in pool])
        result.append(
            dict(
                stage=field,
                denominator=n,
                previous=prev,
                lost=prev - len(pool),
                lost_share=[prev - len(pool), prev] if prev else None,
                **info,
            )
        )
    return result


def group_report(rows):
    history = steps(rows, [], ["strict_out", "ready"])
    checks = ("priced", "no_zero", "transfer", "clear")

    def select(*fields):
        return [r for r in rows if r["covered"] and all(r[k] for k in fields)]

    def describe(fields):
        selected = select(*fields)
        return feed.profile(rows, [r["day"] for r in selected])

    complete = select("priced", "transfer", "clear")
    purchases = [
        {
            k: r[k]
            for k in (
                "day",
                "end",
                "strict_in",
                "strict_out",
                "targets",
                "positive",
                "zero",
                "pending",
            )
        }
        for r in complete
    ]
    for v in purchases:
        feed.require(v["positive"] + v["zero"] == v["targets"], "Полная цена")
    return dict(
        history=history,
        nominal_counts={
            k: sum(r[k] for r in select())
            for k in ("targets", "positive", "zero", "missing")
        },
        zero_dates=sum(r["zero"] > 0 for r in select()),
        min_zero=min((r["zero"] for r in select()), default=None),
        active=sum(r["ready"] for r in rows),
        guaranteed_overlap=sum(r["common_min"] > 0 for r in rows),
        strict_in=sum(r["strict_in"] for r in rows),
        strict_boundary=[r["day"] for r in rows if r["first_dependent"]],
        separate_inputs={
            scope: steps(
                rows, ["covered"] + ([] if scope == "all" else [scope]), checks
            )
            for scope in ("all", "strict_in", "strict_out")
        },
        rights_clear=describe(["clear"]),
        priced_transfer=describe(["priced", "transfer"]),
        omit_one={k: describe([x for x in checks if x != k]) for k in checks},
        purchases=purchases,
    )


def calculate():
    cases = feed.cases()
    tables = {g: [calendar_row(r, g) for r in cases] for g in feed.GROUPS}
    return {g: group_report(rows) for g, rows in tables.items()}, [
        r for rows in tables.values() for r in rows
    ]


def show(s):
    print(
        f"Сигнал {s['day']}   Группа {s['group']}   Вход без зависимости от подстановки {yn(s['strict_in'])}"
    )
    print(f"Выбор бумаг {yn(s['ready'])}   Причина {s['reason']}")
    print(
        "Положительные цели   "
        + "   ".join(f"{b} {n}" for b, n in s["by_book"].items())
    )
    print(
        f"Общих выпусков от {s['intersection'][0]} до {s['intersection'][1]} по известным размерам"
    )


def yn(value):
    return {True: "да", False: "нет", None: "вне охвата"}[value]


def show_month(v):
    show(v["signal"])
    print(
        f"Закрытие {v['end']}   Без зависимости от подстановки {yn(v['phase']['strict_out'])}"
    )
    if v["lots"] is None:
        print("Отдельные входы в целые позиции вне охвата")
        return
    print("Книга    Цели    Куплено бумаг*   Ноль   Нет цены   Перенесено*")
    for b, x in v["lots"].items():
        print(
            f"{b:<7}{x['targets']:6}{x['positive']:18}{x['zero']:7}{x['missing']:11}{x['transferred']:14}"
        )
    print("* Число выпусков в модели, не количество акций")
    print(
        f"Видимые права без выявленных пробелов и с общей сессией {yn(v['rights']['clear'])}"
    )
    print(f"Проход всех целей и перенос {yn(v['entry']['passed'])}")
    print("Входы независимы. Фактическое исполнение и доступность денег неизвестны")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", choices=("signal", "month", "summary"), nargs="?", default="summary"
    )
    parser.add_argument("day", nargs="?")
    parser.add_argument("--group", choices=feed.GROUPS, default="HBM")
    parser.add_argument("--json", action="store_true")
    a = parser.parse_args()
    g = a.group
    if a.mode == "summary":
        if a.day:
            parser.error("Для сводки дата не нужна")
        v = calculate()[0][g]
    else:
        source = feed.signals() if a.mode == "signal" else feed.cases()
        row = next((x for x in source if x["day"] == a.day), None)
        if row is None:
            parser.error("Укажите дату сигнала из календаря в формате ГГГГ-ММ-ДД")
        v = (signal if a.mode == "signal" else month)(row, g)
    if a.json:
        print(json.dumps(v, ensure_ascii=False, allow_nan=False))
    elif a.mode == "signal":
        show(v)
    elif a.mode == "month":
        show_month(v)
    else:
        stages = v["separate_inputs"]["all"]
        print(
            f"Группа {g}   Сигналов {v['history'][0]['count']}   Выбор бумаг {v['active']}"
        )
        print(
            f"Без зависимости от подстановки {v['history'][1]['count']}, с выбором бумаг {v['history'][2]['count']}"
        )
        print(
            f"Отдельных дат входа {stages[0]['count']}, с полными ценами и переносом купленного {v['priced_transfer']['count']}"
        )
        print(
            f"Из них с общей сессией без видимого пробела прав {len(v['purchases'])}, при покупке всех целей {stages[-1]['count']}"
        )
        print("Непрерывный счет в целых акциях не установлен")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise SystemExit("STOP - календарь или входные данные") from None
