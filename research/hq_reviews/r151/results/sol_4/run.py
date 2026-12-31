"""Сводки сокращения покупок R151. Количества остаются в памяти"""

import csv
import json
from pathlib import Path
import sys


COVERAGE = ("UNKNOWN", "FULL", "PARTIAL")
OUTCOMES = ("KEEP_ACTIVE", "KEEP_EMPTY", "TRIM_ACTIVE", "TRIM_EMPTY", "STOP")
TRIM_TYPES = ("BUY", "SELL", "MIXED")
CELLS = ("both", "k_only", "j_only", "neither")


def _counts(keys):
    return dict.fromkeys(keys, 0)


def _empty(feed):
    return {
        label: {
            str(d): {
                "arms": {
                    arm: dict(
                        cases=0,
                        outcomes=_counts(OUTCOMES),
                        trim_types=_counts(TRIM_TYPES),
                        repaired_reasons=_counts(feed.CHECKS),
                        stop_reasons=_counts(feed.CHECKS),
                        stop_frozen_issuer=0,
                    )
                    for arm in feed.ARMS
                },
                "paired": dict(cases=0, status="UNKNOWN", **_counts(CELLS)),
            }
            for d in feed.RADII
        }
        for label in COVERAGE
    }


def _frozen_issuer_block(row, target, d, feed):
    top = max(row["frozen"], default=feed.ZERO)
    if not top:
        return False
    sale = sum(
        (z * (m - n) for z, m, n in zip(row["z"], row["m"], target, strict=True) if m > n),
        feed.ZERO,
    )
    fee = feed.F * (row["e"] + sale)
    stressed_net = 1 - d * row["C"] + 2 * d * top - fee
    return stressed_net / 10 < (1 + d) * top


def _trial(row, arm, d, feed, api):
    boundary = api._search(row, arm, d)
    target = row["plans"][arm]["n"]
    if boundary.status == "STOP":
        frozen = _frozen_issuer_block(row, target, d, feed)
        feed.require(not frozen or "issuer" in boundary.zero_failed, "Лимит замороженного выпуска")
        return dict(outcome="STOP", trim_type=None, reasons=boundary.zero_failed, frozen=frozen)

    if boundary.status == "TRIM":
        blocked_next = feed.scale(row, target, boundary.next_scale)
        feed.require(
            min(feed.scores(row, boundary.n, d, short=True).values()) >= 0
            and min(feed.scores(row, blocked_next, d, short=True).values()) < 0
            and all(
                min(n, m) == min(q, m) and n <= q
                for n, q, m in zip(boundary.n, target, row["m"], strict=True)
            ),
            "Предельные ступени и сохранение продаж",
        )
    signed = feed.signed(row, boundary.n)
    buy = any(q is not None and q > 0 for q in signed)
    sell = any(q is not None and q < 0 for q in signed)
    trade = buy or sell
    kind = None
    if boundary.status == "TRIM" and trade:
        kind = "MIXED" if buy and sell else "BUY" if buy else "SELL"
    return dict(
        outcome=f"{boundary.status}_{'ACTIVE' if trade else 'EMPTY'}",
        trim_type=kind,
        reasons=boundary.original_failed,
        frozen=False,
    )


def _accumulate(book, labels, trials, d):
    for arm, trial in trials.items():
        dest = book[labels[arm]][str(d)]["arms"][arm]
        dest["cases"] += 1
        outcome = trial["outcome"]
        dest["outcomes"][outcome] += 1
        if outcome == "STOP":
            dest["stop_frozen_issuer"] += trial["frozen"]
            for reason in trial["reasons"]:
                dest["stop_reasons"][reason] += 1
        elif outcome.startswith("TRIM"):
            if trial["trim_type"] is not None:
                dest["trim_types"][trial["trim_type"]] += 1
            for reason in trial["reasons"]:
                dest["repaired_reasons"][reason] += 1

    if labels["K"] == labels["J"]:
        pair = book[labels["K"]][str(d)]["paired"]
        k, j = (trials[arm]["outcome"].endswith("_ACTIVE") for arm in ("K", "J"))
        cell = "both" if k and j else "k_only" if k else "j_only" if j else "neither"
        pair[cell] += 1
        pair["cases"] += 1
        pair["status"] = "OK"


def _r150_check(row, arm, feed):
    n = row["plans"][arm]["n"]
    current = feed.scores(row, n, feed.ZERO, short=True)
    old = feed.old.scores(row, n, short=True)
    feed.require(
        min(current["past"], current["current"]) == old["remaining"]
        and all(current[k] == old[k] for k in ("free", "due", "issuer", "stocks")),
        "Обратная сверка R150",
    )


def analyze(rows, feed, api):
    expected = tuple((day, book) for day in feed.DAYS for book in feed.BOOKS)
    feed.require(
        tuple((row["day"], row["book"]) for row in rows) == expected
        and all("r" not in row for row in rows),
        "Календарь сигнала",
    )
    books = {book: _empty(feed) for book in feed.BOOKS}
    active_months = {arm: set() for arm in feed.ARMS}
    eligible_months = set()
    control_states = 0
    for row in rows:
        book = books[row["book"]]
        labels = {arm: row["plans"][arm]["status"] for arm in feed.ARMS}
        if row["C"] == 0:
            for arm in feed.ARMS:
                _r150_check(row, arm, feed)
            control_states += 1
        for d in feed.RADII:
            trials = {arm: _trial(row, arm, d, feed, api) for arm in feed.ARMS}
            _accumulate(book, labels, trials, d)
            if d == feed.PRIMARY:
                if all(label == "UNKNOWN" for label in labels.values()):
                    eligible_months.add(row["day"])
                for arm, label in labels.items():
                    if label == "UNKNOWN" and trials[arm]["outcome"].endswith("_ACTIVE"):
                        active_months[arm].add(row["day"])

    for book in books.values():
        for group in book.values():
            for data in group.values():
                pair = data["paired"]
                feed.require(sum(pair[k] for k in CELLS) == pair["cases"], "Парный итог")
                for arm in data["arms"].values():
                    count = arm["outcomes"]
                    feed.require(
                        sum(count.values()) == arm["cases"]
                        and sum(arm["trim_types"].values()) == count["TRIM_ACTIVE"]
                        and arm["stop_frozen_issuer"] <= arm["stop_reasons"]["issuer"] <= count["STOP"],
                        "Счетчики ступеней",
                    )

    return dict(
        status="OK",
        signals_per_book=len(feed.DAYS),
        primary_status="UNKNOWN",
        primary_radius=str(feed.PRIMARY),
        r150_unchanged_scores_checked=control_states,
        primary_months=dict(
            eligible=len(eligible_months),
            **{arm: len(months) for arm, months in active_months.items()},
        ),
        actual_prices="UNKNOWN",
        actual_execution="UNKNOWN",
        annual_risk="UNKNOWN",
        books=books,
    )


def _sum(books, group, radius, arm):
    rows = [book[group][radius]["arms"][arm] for book in books.values()]
    results = {name: sum(row["outcomes"][name] for row in rows) for name in OUTCOMES}
    return dict(
        cases=sum(row["cases"] for row in rows),
        stop_frozen_issuer=sum(row["stop_frozen_issuer"] for row in rows),
        **results,
    )


def section(summary):
    books = {book: summary["books"][book] for book in ("H", "B", "M")}
    arms = ("K", "J")
    radius = summary["primary_radius"]
    labels = {
        "KEEP_ACTIVE": "KEEP с действием",
        "KEEP_EMPTY": "KEEP без действия",
        "TRIM_ACTIVE": "TRIM с действием",
        "TRIM_EMPTY": "TRIM без действия",
        "STOP": "STOP",
    }
    outcome_header = " | ".join(labels[key] for key in OUTCOMES)
    k, j = (_sum(books, "UNKNOWN", radius, arm) for arm in arms)
    k_active = k["KEEP_ACTIVE"] + k["TRIM_ACTIVE"]
    j_active = j["KEEP_ACTIVE"] + j["TRIM_ACTIVE"]
    lines = [
        "# Сокращение покупок при замороженных позициях",
        "",
        f"При диапазоне стоимости замороженных позиций ±10% условные ненулевые "
        f"действия получены у K в {k_active} из {k['cases']} состояний UNKNOWN "
        f"и у J в {j_active} из {j['cases']}. Сокращение покупок увеличило число "
        f"допущенных непустых пакетов на {k['TRIM_ACTIVE']} у K и на {j['TRIM_ACTIVE']} у J",
        "",
        "После округления заявок продажи фиксируются. У каждой продажи "
        "известной бумаги может остаться одна акция. Покупки проверяются "
        "при полном исполнении. В каждой замороженной позиции меняется только "
        "оценка, и операция по ней остается недоступной. Доступная касса "
        "и ранее начатые обязательства фиксированы. Лимиты и защита "
        "сегодняшнего годового старта считаются от капитала с измененной оценкой",
        "",
        "| Счет | План | UNKNOWN | Исходное действие | Добавлено непустых действий | "
        "Исходно пусто | Добавлено пустых пакетов | STOP | Из STOP с лимитом замороженного выпуска |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, book in books.items():
        for arm in arms:
            stats = book["UNKNOWN"][radius]["arms"][arm]
            c = stats["outcomes"]
            lines.append(
                f"| {name} | {arm} | {stats['cases']} | {c['KEEP_ACTIVE']} | {c['TRIM_ACTIVE']} | "
                f"{c['KEEP_EMPTY']} | {c['TRIM_EMPTY']} | {c['STOP']} | {stats['stop_frozen_issuer']} |"
            )

    m = summary["primary_months"]
    lines += [
        "",
        f"Группа UNKNOWN занимает {m['eligible']} разных месяцев на трех счетах. "
        f"Число разных месяцев с ненулевыми действиями составило {m['K']} у K и {m['J']} у J. "
        "Общие для счетов даты посчитаны один раз. "
        "Пустой пакет означает отсутствие известных заявок в текущем составе. "
        "Подтвержденные выходы уже входят в исходное состояние",
        "",
        "Парная таблица показывает допуск непустых пакетов после сокращения покупок",
        "",
        "| Счет | Пар UNKNOWN | Оба | Только K | Только J | Ни один |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, book in books.items():
        pair = book["UNKNOWN"][radius]["paired"]
        cells = " | ".join(str(pair[key]) for key in CELLS)
        if not pair["cases"]:
            cells = " | ".join(["UNKNOWN"] * len(CELLS))
        lines.append(f"| {name} | {pair['cases']} | {cells} |")

    lines += [
        "",
        f"| Диапазон | План | UNKNOWN | {outcome_header} |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for d, pct in (("0", "0%"), ("1/10", "10%"), ("1", "100%")):
        for arm in arms:
            counts = _sum(books, "UNKNOWN", d, arm)
            values = " | ".join(str(counts[key]) for key in OUTCOMES)
            lines.append(f"| {pct} | {arm} | {counts['cases']} | {values} |")

    lines += [
        "",
        f"| Покрытие при диапазоне 10% | План | Состояний | {outcome_header} |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for group in ("FULL", "PARTIAL"):
        for arm in arms:
            counts = _sum(books, group, radius, arm)
            values = " | ".join(str(counts[key]) for key in OUTCOMES)
            lines.append(f"| {group} | {arm} | {counts['cases']} | {values} |")

    repaired = {
        arm: {
            reason: sum(b["UNKNOWN"][radius]["arms"][arm]["repaired_reasons"][reason] for b in books.values())
            for reason in ("past", "issuer")
        }
        for arm in ("K", "J")
    }
    lines += [
        "",
        f"При диапазоне ±10% сокращение устранило нехватку запаса по прежним срокам "
        f"у {repaired['K']['past']} пакетов K и {repaired['J']['past']} пакетов J. "
        f"У J оно также устранило нарушение лимита выпуска в "
        f"{repaired['J']['issuer']} пакетах. При нуле покупок лимит замороженного выпуска "
        f"оставался нарушен в {k['stop_frozen_issuer']} из {k['STOP']} случаев STOP у K и "
        f"в {j['stop_frozen_issuer']} из {j['STOP']} случаев STOP у J",
        "",
        "KEEP сохраняет исходные заявки, TRIM дает последний допустимый целый "
        "пакет с теми же продажами. STOP возникает при отрицательном запасе "
        "даже у пакета с нулем покупок. Счетчики причин учитывают совпадения "
        "нескольких ограничений в одном состоянии. Типы восстановленных "
        "действий и причины по отдельным срокам приведены в [frontier.csv](frontier.csv)",
        "",
        "С уменьшением покупок стоимость позиций и комиссия снижаются, а "
        "деньги до покупки и после расчета растут. Для любого сценария "
        "сокращение вложений на единицу уменьшает стоимость уцелевших "
        "позиций не более чем на единицу, а кассу увеличивает на единицу "
        "с комиссией. Оба старых обязательства и требование от нового "
        "капитала поэтому выполнить легче. Лимиты после комиссии также "
        "ослабевают. Допустимые пакеты образуют начальный участок "
        "покоординатно растущих ступеней",
        "",
        "Для заказа b акций ступени расположены в точках j/b, где j - целое "
        "число. При максимуме заказов B расстояние между различными порогами "
        "не меньше 1/B². Точная сетка с этим шагом попадает в каждый "
        "полуоткрытый интервал ступени. Последний допустимый вектор определен "
        "на целых индексах сетки, затем отдельно проверена первая запрещенная "
        "ступень по точному рациональному порогу. Одновременные переходы "
        "в нескольких покупках проверяются как один пакет",
        "",
        "Для замороженной бумаги худший лимит отдельного выпуска сравнивает "
        "ее верхнюю стоимость с меньшей оценкой остальных замороженных позиций. "
        "При нуле покупок остается комиссия по подтвержденным выходам и "
        "фиксированным продажам. Запас такого выпуска равен "
        "(1 − dC + 2dcᵢ − g)/10 − (1 + d)cᵢ, где C - суммарная замороженная "
        "доля, cᵢ - исходная доля выпуска и g - комиссия. Отрицательный "
        "запас при нулевых покупках сохраняет блокировку в этом семействе пакетов",
        "",
        "Вымышленный пакет. Входящий капитал 100 условных единиц, доступная "
        "касса 5,005, подтвержденные выходы 81,995. У замороженной бумаги "
        "исходная стоимость 3. Из четырех известных акций по 2,5 продаются "
        "две, из этой продажи может остаться одна акция. Заявки покупают "
        "три акции по 2 и две по 3, старые пороги 60 и 65, новый порог "
        "составляет 75% переоцененного капитала. При диапазоне ±10% последний "
        "допустимый пакет покупает по одной акции обоих выпусков на интервале "
        "[1/2, 2/3). Касание резерва 5,005 допускается. На 2/3 покупка "
        "становится равна двум акциям по 2 и одной по 3, резерв 7,007 "
        "превышает доступные деньги",
        "",
        f"В {summary['r150_unchanged_scores_checked']} состояниях без замороженной стоимости "
        "контроль при нулевом диапазоне воспроизвел запасы R150. "
        "Статус покрытия относится к исходному состоянию. Защита условна при "
        "заданного интервала, подтвержденной выручки к оценке и возможности "
        "последующей ликвидации. Фактические цены замороженных позиций, "
        "исполнение и годовой риск имеют статус UNKNOWN",
        "",
    ]
    return "\n".join(lines)


def write(out, summary):
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    fields = (
        "book", "coverage", "radius", "arm", "cases", *OUTCOMES, *TRIM_TYPES, "stop_frozen_issuer",
        "repaired_free", "repaired_due", "repaired_past", "repaired_current",
        "repaired_issuer", "repaired_stocks",
        "stop_free", "stop_due", "stop_past", "stop_current", "stop_issuer", "stop_stocks",
    )
    with (out / "frontier.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for book, data in summary["books"].items():
            for coverage, radii in data.items():
                for radius, group in radii.items():
                    for arm, counts in group["arms"].items():
                        writer.writerow(dict(
                            book=book, coverage=coverage, radius=radius, arm=arm,
                            cases=counts["cases"], **counts["outcomes"], **counts["trim_types"],
                            stop_frozen_issuer=counts["stop_frozen_issuer"],
                            **{f"repaired_{k}": v for k, v in counts["repaired_reasons"].items()},
                            **{f"stop_{k}": v for k, v in counts["stop_reasons"].items()},
                        ))
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(argv):
    repo, out, data = (Path(arg).resolve() for arg in argv)
    if out.exists() or out.is_relative_to(repo):
        raise ValueError("Нужен новый выход вне репозитория")
    sys.path.insert(0, str(repo / "research" / "hq_reviews"))
    from r151 import feed
    from r151.results.sol_4 import api

    rows = tuple(feed.walk(data))
    write(out, analyze(rows, feed, api))


if __name__ == "__main__":
    main(sys.argv[1:])
