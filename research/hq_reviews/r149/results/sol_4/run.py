"""Счетчики допустимости частичного исполнения R149, только по сигналу"""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys


LEVELS = (("ge_1pct", Q(1, 100)), ("ge_10pct", Q(1, 10)), ("x_one", Q(1)))
WINDOWS = ("all", "active")
ARM_COUNTS = (
    "admissible",
    "stop",
    "no_sales",
    "x_zero",
    "ge_1pct",
    "ge_10pct",
    "x_one",
    "proportional_looser",
    "proportional_only_1pct",
    "proportional_only_10pct",
    "proportional_only_all_sales",
)
PAIR_COUNTS = ("comparable", "same", "j_higher", "k_higher", "stop")
BOUND_COUNTS = ("x_below_one", "x_zero", "full_fill_stop")


def _trial(api, row, arm):
    constraints = api._constraints(row, arm)
    if constraints is None:
        return dict(stop="BASE_STOP", causes=[])
    independent, proportional = constraints
    rob, prop = api._threshold(independent), api._threshold(proportional)
    if rob is None:
        if prop is not None:
            raise ValueError("Разные статусы полного исполнения")
        causes = [name for name in api.CAUSES if any(
            line.name == name and line.margin < 0 for line in independent
        )]
        return dict(stop="FULL_FILL_STOP", causes=causes)

    x = rob["x"]
    if (
        prop is None or x > prop["x"]
        or any(line.margin - x * line.erosion < 0 for line in independent)
        or (x < 1 and not rob["binding"])
    ):
        raise ValueError("Некорректная граница")
    return dict(
        stop=None,
        robust=rob,
        proportional=prop["x"],
        no_sales=row["plans"][0][api.ARMS[arm]]["sells"] == 0,
    )


def _counter(names):
    return Counter(dict.fromkeys(names, 0))


def _panel(api):
    return dict(
        months=0,
        paired=_counter(PAIR_COUNTS),
        arms={
            arm: dict(
                counts=_counter(ARM_COUNTS),
                stops=_counter(("BASE_STOP", "FULL_FILL_STOP")),
                binding={key: _counter(api.CAUSES) for key in BOUND_COUNTS},
            )
            for arm in api.ARMS
        },
    )


def _count(panel, trials):
    panel["months"] += 1
    for arm, trial in trials.items():
        dest = panel["arms"][arm]
        counts = dest["counts"]
        if trial["stop"]:
            counts["stop"] += 1
            dest["stops"][trial["stop"]] += 1
            dest["binding"]["full_fill_stop"].update(trial["causes"])
            continue

        robust = trial["robust"]
        x, prop = robust["x"], trial["proportional"]
        counts["admissible"] += 1
        counts["no_sales"] += trial["no_sales"]
        counts["x_zero"] += x == 0
        for key, threshold in LEVELS:
            counts[key] += x >= threshold
        counts["proportional_looser"] += prop > x
        counts["proportional_only_1pct"] += x < Q(1, 100) <= prop
        counts["proportional_only_10pct"] += x < Q(1, 10) <= prop
        counts["proportional_only_all_sales"] += x < 1 <= prop
        if x < 1:
            dest["binding"]["x_below_one"].update(robust["binding"])
        if x == 0:
            dest["binding"]["x_zero"].update(robust["binding"])

    pair = panel["paired"]
    if any(trial["stop"] for trial in trials.values()):
        pair["stop"] += 1
    else:
        j, k = (trials[arm]["robust"]["x"] for arm in ("J", "K"))
        key = "same" if j == k else "j_higher" if j > k else "k_higher"
        pair[key] += 1
        pair["comparable"] += 1


def analyze(rows, api, feed):
    dates = tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
    books = {book: {window: _panel(api) for window in WINDOWS} for book in feed.BOOKS}
    observed = {book: [] for book in feed.BOOKS}
    active = {book: [] for book in feed.BOOKS}
    for row in rows:
        feed.require("r" not in row, "Поле исхода в потоке сигнала")
        key = row["book"]
        observed[key].append((row["day"], row["end"]))
        trials = {arm: _trial(api, row, arm) for arm in api.ARMS}
        _count(books[key]["all"], trials)
        if row["ready"]:
            active[key].append(row["day"])
            _count(books[key]["active"], trials)

    for book, data in books.items():
        feed.require(tuple(observed[book]) == dates, "Календарь")
        feed.require(len(active[book]) == 205 and active[book] == active["H"], "Активная сетка")
        for panel in data.values():
            paired = panel["paired"]
            feed.require(
                paired["same"] + paired["j_higher"] + paired["k_higher"] == paired["comparable"]
                and paired["comparable"] + paired["stop"] == panel["months"],
                "Знаменатели сравнений",
            )
            for arm in panel["arms"].values():
                c = arm["counts"]
                feed.require(
                    c["admissible"] + c["stop"] == panel["months"]
                    and c["stop"] == sum(arm["stops"].values())
                    and c["no_sales"] <= c["x_one"] <= c["ge_10pct"] <= c["ge_1pct"]
                    <= c["admissible"] - c["x_zero"],
                    "Счетчики порогов",
                )

    return dict(
        status="PARTIAL" if any(b["all"]["paired"]["stop"] for b in books.values()) else "OK",
        scope=feed.scope(rows),
        funding_pct=0,
        commission_bp_per_side=10,
        denominator=dict(all=len(dates), active=205, scope="общие даты H, B и M"),
        actual_fills="UNKNOWN",
        market_depth="UNKNOWN",
        annual_var="UNKNOWN",
        books=books,
    )


def section(summary):
    books = summary["books"]
    active_counts = {
        arm: sum((Counter(b["active"]["arms"][arm]["counts"]) for b in books.values()), Counter())
        for arm in ("J", "K")
    }
    active_pairs = sum((Counter(b["active"]["paired"]) for b in books.values()), Counter())
    false_pass = sum(
        b["active"]["arms"][arm]["counts"]["proportional_looser"]
        for b in books.values() for arm in ("J", "K")
    )
    threshold_passes = {
        level: sum(
            b["active"]["arms"][arm]["counts"][f"proportional_only_{level}"]
            for b in books.values() for arm in ("J", "K")
        )
        for level in ("1pct", "10pct", "all_sales")
    }
    lines = [
        "# Устойчивость к частичному исполнению продаж",
        "",
        f"Порог независимого недоисполнения 1% или выше получен "
        f"в {active_counts['J']['ge_1pct']} из {active_counts['J']['admissible']} планов J и "
        f"в {active_counts['K']['ge_1pct']} из {active_counts['K']['admissible']} планов K. "
        f"Нулевой запас к недоисполнению получен у {active_counts['J']['x_zero']} планов J и "
        f"{active_counts['K']['x_zero']} планов K. Проверка с одинаковым недоисполнением "
        f"всех продаж дала строго больший допуск у {false_pass} планов J и K в сумме",
        "",
        "J выбирает позиции совместно с кассой. K сохраняет продажи полного плана "
        "и пропорционально сокращает покупки под доступные деньги. Оба плана взяты "
        "до зачисления выручки. Допуск x - наибольшая доля каждой заявки на продажу, "
        "которая может остаться неисполненной независимо от других. Для покупки "
        "допускается любая исполненная доля. Цена сигнала фиксирована, комиссия "
        "10 б.п. начисляется только на исполненное",
        "",
        "| Счет | План | Допущено из 205 | x = 0 | x ≥ 1% | x ≥ 10% | x = 1 | Из них без продаж | "
        "Пропорциональная граница выше |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, by_window in books.items():
        for arm, result in by_window["active"]["arms"].items():
            c = result["counts"]
            lines.append(
                f"| {book} | {arm} | {c['admissible']} | {c['x_zero']} | {c['ge_1pct']} | "
                f"{c['ge_10pct']} | {c['x_one']} | {c['no_sales']} | {c['proportional_looser']} |"
            )

    lines += [
        "",
        "Пороги в таблице относятся к доле каждой заявки на продажу. Столбцы "
        "x ≥ 1%, x ≥ 10% и x = 1 вложены друг в друга. Для каждой строки знаменатель долей - "
        "число допустимых активных планов. x = 1 без продаж означает, что "
        "сценарий недоисполнения пуст. Общая сетка состоит из 270 месячных "
        "переходов на счет, 205 из них с выбором бумаг. H, B и M используют "
        "одни и те же даты",
        "",
        f"При порогах 1%, 10% и 100% всех продаж пропорциональная проверка давала "
        f"допуск, который теряется при независимом исполнении, соответственно у "
        f"{threshold_passes['1pct']}, {threshold_passes['10pct']} и "
        f"{threshold_passes['all_sales']} активных планов J и K на трех счетах",
        "",
        "| Счет | Сопоставимо из 205 | J выше K | K выше J | Равны | STOP |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, by_window in books.items():
        p = by_window["active"]["paired"]
        lines.append(
            f"| {book} | {p['comparable']} | {p['j_higher']} | {p['k_higher']} | "
            f"{p['same']} | {p['stop']} |"
        )

    lines += [
        "",
        f"В {active_pairs['k_higher']} из {active_pairs['comparable']} сопоставимых активных "
        f"случаев K выдержал больший пропуск продаж. J имел больший допуск в "
        f"{active_pairs['j_higher']} случаях. Граница зависит от запаса при полном исполнении "
        "и от того, как быстро он расходуется при недоисполнении каждой продажи",
        "",
        "| План | Связал D₁ | Связал D₂ | Связал лимит бумаги | Связал лимит акций |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for arm in ("J", "K"):
        bound = sum(
            (Counter(b["active"]["arms"][arm]["binding"]["x_below_one"]) for b in books.values()),
            Counter(),
        )
        lines.append(f"| {arm} | {bound['D1']} | {bound['D2']} | {bound['NAME_LIMIT']} | {bound['STOCK_LIMIT']} |")

    lines += [
        "",
        "Причины относятся к границе x < 1. При касании нескольких условий "
        "случай входит в каждый соответствующий столбец. Сегодняшняя касса "
        "проверяется при полном исполнении покупок до поступления выручки. "
        "Ее запас не зависит от того, какая часть продаж исполнится. Если "
        "полное исполнение уже недопустимо или план отсутствует, статус STOP. "
        "Причины STOP и счетчики по всем 270 переходам приведены в [summary.json](summary.json)",
        "",
        "Пусть sᵢ - запланированная продажа i, L = Σsᵢ, а v - ставка комиссии с "
        "продажи. При полном исполнении план имеет капитал после расходов N, "
        "вложения Y, деньги b и позиции qᵢ. Поступления от исполненных продаж "
        "доступны до обоих сроков. Полное исполнение покупок дает наименьший "
        "запас по каждому условию. Дополнительная покупка расходует номинал с "
        "комиссией и может вернуть к сроку лишь стрессовую долю номинала. "
        "Она же увеличивает позицию и уменьшает капитал после комиссии. "
        "Для обоих сроков и общего лимита акций "
        "худший случай оставляет неисполненной долю x всех продаж. При каждом "
        "сроке остаток по бумаге дает не больше kⱼ на единицу номинала, а "
        "исполненная продажа приносит 1 − v, что больше kⱼ",
        "",
        "При потере бумаги i запас на сроке j уменьшается относительно полного "
        "исполнения на x[(1 − v − kⱼ)L + kⱼsᵢ]. Здесь k₁ = 0,75 до продажи "
        "уцелевших бумаг, k₂ = 0,75(1 − v) после нее. Исходный запас равен "
        "b + kⱼ(Y − qᵢ) − Dⱼ. Для общего лимита 80% исходный запас равен "
        "0,8N − Y и уменьшается на x(1 − 0,8v)L",
        "",
        "Для лимита 10% по бумаге i худшее сочетание задерживает только ее продажу. "
        "Остальные продажи исполняются полностью и их комиссия уменьшает капитал, "
        "от которого считается лимит. Исходный запас 0,1N − qᵢ уменьшается на "
        "x(1 − 0,1v)sᵢ. При пропорциональном недоисполнении запас уменьшается на "
        "x(sᵢ − 0,1vL), поскольку экономится комиссия по всем продажам. Граница "
        "равна минимуму единицы и отношений исходных запасов к их положительным "
        "скоростям уменьшения. Равенство допустимо, любое увеличение x сверх "
        "внутренней границы нарушает хотя бы одно связывающее условие",
        "",
        "Вымышленный пример. Капитал 1 000 000 USD, в бумаге A было 150 000 USD, "
        "продается 60 000 USD, другие обязательные продажи составляют 400 000 USD. "
        "При недоисполнении 16,60% продажа A оставляет 99 960 USD в этой бумаге. "
        "Если остальные продажи прошли полностью, лимит A равен 99 954,996 USD "
        "и нарушен. Если недоисполнена такая же доля каждой продажи, лимит "
        "равен 99 961,636 USD и эта проверка пропускает нарушение",
        "",
        "Выпуски обязательного выхода вне текущего состава свернуты в одну "
        "позицию. Ее остаток не меньше остатка любого отдельного выпуска, "
        "поэтому максимум возможной потери и проверка лимита 10% могут стать "
        "строже. Общая касса, комиссия и сумма акций при таком свертывании "
        "сохраняются. Допуск относится к разовому сценарию с фиксированной ценой. "
        "Фактические исполнения, глубина стакана и годовой VaR остаются UNKNOWN",
        "",
    ]
    return "\n".join(lines)


def write(out, summary):
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    fields = ("book", "window", "arm", "months", *ARM_COUNTS)
    with (out / "tolerance.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for book, by_window in summary["books"].items():
            for window, panel in by_window.items():
                for arm, result in panel["arms"].items():
                    writer.writerow(dict(
                        book=book, window=window, arm=arm, months=panel["months"],
                        **result["counts"],
                    ))
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(argv):
    repo, out, data = (Path(arg).resolve() for arg in argv)
    if out.exists() or out.is_relative_to(repo):
        raise ValueError("Нужен новый выход вне репозитория")
    sys.path.insert(0, str(repo / "research" / "hq_reviews"))
    from r149 import feed
    from r149.results.sol_4 import api

    rows = tuple(feed.walk(data))
    write(out, analyze(rows, api, feed))


if __name__ == "__main__":
    main(sys.argv[1:])
