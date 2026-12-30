"""Фрагмент рукописи по сохраненным заявкам и условию цены"""

from collections import Counter
from decimal import Decimal


SIDES = {"BUY": "Покупка", "SELL": "Продажа"}


def _show(value):
    if value is None:
        return "UNKNOWN"
    result = Decimal(value.numerator) / Decimal(value.denominator)
    return format(result, ".2f").replace(".", ",")


def _limits_line(row):
    state = "проходит" if row["within"] else "за лимитом"
    return (
        f'| {row["version"]} / {row["model"]} | {SIDES[row["side"]]} | {row["execution"]} | {row["issue"]} | '
        f'{_show(row["close"])} | {_show(row["limit"])} | {state} | '
        f'{_show(row["touch_usd"])} / {_show(row["touch_bp"])} | '
        f'{_show(row["cent_flip_price"])} | {_show(row["cent_flip_usd"])} / {_show(row["cent_flip_bp"])} |'
    )


def section(tables, result):
    _, _, supports, exceptions, needs, nearest = tables
    r68, r70 = (result["versions"][version] for version in ("R68", "R70"))
    sample = next(r for r in supports if (r["version"], r["model"], r["issue"]) == ("R68", "H", 258))
    lines = [
        "# Какой пробел цены влияет на проверку лимита",
        "",
        "Проверка охватывает сохраненные заявки США в R68 за 2020 год и раздельных годовых книгах R70 "
        "за 2019, 2020 и 2021 годы. В R68 дата следующей сессии взята из пакета. В R70 взята ближайшая "
        "следующая дата из дневного календаря той же книги. Связь с исполнением требует однозначного "
        "совпадения выпуска и сессии внутри книги, равенства количества со знаком и соблюдения лимита",
        "",
        "| Выборка | Сторона | Подано | Исполнено | Сохранен явный ноль | Нет строки исполнения |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for version, data in result["versions"].items():
        for side, counts in data["sides"].items():
            lines.append(
                f'| {version} | {SIDES[side]} | {counts["orders"]} | {counts["filled"]} | '
                f'{counts["saved_zero_fill"]} | {counts["no_fill_row"]} |'
            )
    lines.extend([
        "",
        f'В R68 явно отмечены {r68["required_exits"]} обязательных выходов. Все '
        f'{r68["required_exits_filled"]} закрыты на полное количество. В R70 признак обязательного выхода '
        "отсутствует в выданной проекции",
        "",
        "## Цена сигнала и цена проверки",
        "",
        "Цена сигнала задает лимит. При отметке P в центах лимит покупки равен floor(105P/100), "
        "лимит продажи равен ceil(95P/100). Цена C следующего закрытия отвечает за условие C ≤ L при "
        "покупке и C ≥ L при продаже. Для сравнения с S04 принято локальное совпадение номинальных "
        "единиц книги и панели. Количество книги берется из записи без дополнительного умножения",
        "",
        "| Выборка | Ключей выпуска и даты на сигнале | Сигнал S04, подач / ключей | "
        "Отдельная сигнальная опора, подач / ключей | Следующее закрытие S04, подач / ключей | "
        "Цена проверки в журнале, подач / ключей |",
        "|---|---:|---:|---:|---:|---:|",
    ])
    for version, data in result["versions"].items():
        lines.append(
            f'| {version} | {data["signal_keys"]} | {data["signal_s04_orders"]} / {data["signal_s04_keys"]} | '
            f'{data["signal_support_orders"]} / {data["signal_support_keys"]} | '
            f'{data["execution_s04_orders"]} / {data["execution_s04_keys"]} | '
            f'{data["execution_archive_orders"]} / {data["execution_archive_keys"]} |'
        )
    lines.extend([
        "",
        f'Формула воспроизводит лимиты всех подач, {r68["signal_rule_match"]} в R68 и '
        f'{r70["signal_rule_match"]} в R70. Для {result["support_keys"]} сигнальных ключей вне S04 отдельная отметка '
        f'подтверждает арифметику лимита {len(supports)} подач. Например, выпуск {sample["issue"]} '
        f'в книге {sample["model"]} R68 на {sample["signal"]} имеет сигнальную отметку '
        f'{_show(sample["mark"])} USD и лимит покупки {_show(sample["limit"])} USD. Проверка на '
        f'{sample["execution"]} берет отдельную цену S04 {_show(sample["execution_s04_close"])} USD',
        "",
        "По всем подачам доступные варианты main, cta_first и цены исходных путей S04 совпали. "
        f'Число изменений условия цены составило {r68["observed_switches"]} в R68 и '
        f'{r70["observed_switches"]} в R70. Все сохраненные цены проверки совпали с main, '
        f'{r68["archive_matches_s04_price"]} в R68 и {r70["archive_matches_s04_price"]} в R70',
        "",
        "## Расстояние до равенства и смены условия",
        "",
        "Запас со знаком равен L − C для покупок и C − L для продаж. Абсолютное значение дает "
        "расстояние до равенства в USD за акцию. Для перевода в б.п. расстояние делится на C и "
        "умножается на 10 000. Равенство допустимо. На сетке в один цент при целочисленном лимите в центах "
        "из проходящего случая первая цена за лимитом равна L + 0,01 у покупок и L − 0,01 у продаж. "
        "Из непроходящего случая достаточно дойти до L. Порог на сетке характеризует арифметику записанных цен. "
        "В таблице приведены ближайшие к равенству подачи по USD среди сохраненных цен проверки",
        "",
        "| Выборка / книга | Сторона | Проверка | Выпуск | C, USD | L, USD | Условие | "
        "До равенства, USD / б.п. | Цена смены, USD | До смены, USD / б.п. |",
        "|---|---|---|---:|---:|---:|---|---:|---:|---:|",
    ])
    archive = [r for r in nearest if r["mode"] == "archive" and r["condition"] == "ALL"]
    lines.extend(_limits_line(r) for r in archive if r["metric"] == "usd")
    in_bp = [r for r in archive if r["metric"] == "bp"]
    relative = ", ".join(
        f'{r["version"]}, {SIDES[r["side"]].lower()} по выпуску {r["issue"]} '
        f'{r["execution"]} ({_show(r["touch_bp"])} б.п.)'
        for r in in_bp
    )
    lines.extend(["", f"При ранжировании по б.п. ближе к равенству другие подачи. {relative}", ""])
    days = Counter(row["evidence_date"] for row in exceptions)
    peak, count = days.most_common(1)[0]
    lines.extend([
        "## Какие сведения могут изменить вывод",
        "",
        f'В R70 у {r70["no_fill_row"]} подач отсутствует строка исполнения. Для проверки именно по '
        f'архивной цене нужны {len(needs)} разных ключей выпуска, даты и поля, с сохранением привязок '
        f'к книгам. По {r70["no_fill_row_keys_with_other_archive_price"]} ключам цена сохранена в другой книге. '
        "Связь подачи с исполнением устанавливается в ее собственной книге. "
        f'На {peak} приходится {sum(r["date"] == peak for r in needs)} ключей '
        f'и {count} подач. У всех {r70["no_fill_row_s04_fail"]} подач условие на доступной цене S04 '
        "выходит за лимит. Архивное значение, попавшее на допустимую сторону порога, меняет этот вывод "
        "о цене. Первоначальное условие по данным книги и причина отсутствия строки остаются UNKNOWN",
        "",
    ])
    for side in SIDES:
        row = next(r for r in nearest if (r["version"], r["mode"], r["side"], r["condition"], r["metric"])
                   == ("R70", "main", side, "FAIL", "usd"))
        direction = "не выше" if side == "BUY" else "не ниже"
        lines.append(
            f'- {SIDES[side]}, выпуск {row["issue"]}, {row["execution"]}. S04 '
            f'{_show(row["close"])} USD. Архивная цена {direction} {_show(row["limit"])} USD '
            f'прошла бы лимит. Расстояние до этой границы {_show(row["touch_usd"])} USD '
            f'или {_show(row["touch_bp"])} б.п.'
        )
    lines.extend([
        "",
        "Для проверки лимита по всем подачам внутри S04 достаточно существующих отметок. Для неполных "
        "архивных записей поможет подтверждение цены проверки в исходной версии и номинальной единице "
        "каждой затронутой книги. Историческая доступность источника, ликвидность и рыночное исполнение "
        "остаются UNKNOWN. Область вывода ограничена наблюдавшимися подачами этих условных книг. "
        "Допуск к новому торговому расчету STOP",
        "",
    ])
    return "\n".join(lines)
