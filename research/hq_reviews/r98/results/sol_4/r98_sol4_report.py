"""Материал эмпирической главы на том же архивном срезе"""

from fractions import Fraction


def show(value, digits: int = 4) -> str:
    if value in ("", None):
        return "UNKNOWN"
    return format(Fraction(value), f",.{digits}f").replace(",", " ").replace(".", ",")


def usd(value, digits: int = 6) -> str:
    return show(Fraction(value) / 1_000_000, digits) if value not in ("", None) else "UNKNOWN"


def pct(value) -> str:
    return show(100 * Fraction(value), 4) if value not in ("", None) else "UNKNOWN"


def limits_table(rows):
    lines = [
        "| Год | Книга | Цена, б.п. | Цена и касса, б.п. | Разрыв, б.п. | Дата исполнения определяющей заявки |",
        "|---|---|---:|---:|---:|---|",
    ]
    for row in rows:
        lines.append(f"| {row['year']} | {row['model']} | {show(row.get('price_last_bp'))} | "
                     f"{show(row.get('joint_last_bp'))} | {show(row.get('price_minus_joint_bp'))} | "
                     f"{row.get('first_cap_execution_date') or row['status']} |")
    return "\n".join(lines)


def group_table(rows):
    labels = {"LT_20": "До 20", "20_TO_50": "От 20 до 50", "50_TO_100": "От 50 до 100", "GE_100": "От 100"}
    lines = [
        "| Цена, USD | Записанных исполнений | Ценовой расход, USD | Вклад тика, USD | Доля тика в ценовом расходе группы, % | Доля группы в сумме тика, % |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        if row["year"] != "POOLED":
            continue
        lines.append(f"| {labels[row['band']]} | {row['recorded']} | {usd(row['rounded_price_micro'], 4)} | "
                     f"{usd(row['tick_extra_micro'], 4)} | {pct(row['rounding_share_q'])} | "
                     f"{pct(row['contribution_to_total_tick_q'])} |")
    return "\n".join(lines)


def pair_text(pair):
    if len(pair) != 2:
        return "В доступных строках пара с противоположным порядком по центам и б.п. не установлена"
    a, b = pair
    return (
        f"В одной партии {a['model']} на закрытии {a['execution']} сравним две покупки. Для {a['security_id']} "
        f"цена {show(Fraction(a['price_cents'], 100), 2)} USD дает добавку {a['added_cents']} цента "
        f"на акцию и {show(a['realized_price_bp'], 6)} б.п. Для {b['security_id']} "
        f"цена {show(Fraction(b['price_cents'], 100), 2)} USD дает {b['added_cents']} центов и "
        f"{show(b['realized_price_bp'], 6)} б.п. У первой покупки меньше добавка в центах и больше доля цены. "
        f"Ценовые расходы по зафиксированному количеству {abs(a['filled'])} и {abs(b['filled'])} акций "
        f"равны {usd(a['rounded_price_micro'], 2)} и {usd(b['rounded_price_micro'], 2)} USD соответственно. "
        "Сравнение в б.п. использует номинал каждой своей покупки. [Пара сделок](example_pair.csv)"
    )


def dated_example(tables):
    row = next(r for r in tables["annual_limits"] if (r["year"], r["model"]) == ("2020", "B"))
    if row["status"] != "OK" or not row["joint_last_bp"]:
        return "Одна из границ в разобранном стартовом опыте не установлена"
    witness = next(r for r in tables["binding_orders"] if (r["year"], r["model"]) == ("2020", "B"))
    by_rate = {r["bp"]: r for r in tables["costs"] if (r["year"], r["model"]) == ("2020", "B")}
    ten, hundred = by_rate[10], by_rate[100]
    cash_date = ten.get("first_joint_break_date") or "UNKNOWN"
    price_date = hundred.get("first_fail_date") or "UNKNOWN"
    return (
        f"Для B в 2020 покупка {witness['security_id']} от {witness['execution']} определяет ценовую границу. "
        f"Исходная цена {show(Fraction(witness['price_cents'], 100), 2)} USD и лимит "
        f"{show(Fraction(witness['limit_cents'], 100), 2)} USD оставляют {witness['allowance_cents']} цента. "
        f"На {witness['first_bad_cents']} центах лимит нарушается. Ставка касания "
        f"{show(row['price_last_bp'], 6)} б.п., совместная граница {show(row['joint_last_bp'], 6)} б.п., "
        f"разрыв {show(row['price_minus_joint_bp'], 6)} б.п. При 10 б.п. по цене конфликтов {ten.get('conflicts', 'UNKNOWN')}, "
        f"первое совместное препятствие приходится на сигнал {cash_date}. При 100 б.п. первый ценовой конфликт "
        f"датирован исполнением {price_date}. [Контрольные ставки и даты](costs.csv), [свидетели](binding_orders.csv)"
    )


def section(stats, tables) -> str:
    ten = stats["ten_bp_mechanical"]
    observed = stats["limit_statuses"].get("OK", 0)
    missing = sum(row.get("reason") == "NO_OWN_EXECUTION_RECORD" for row in tables["limits"])
    cash_first = sum(r.get("price_in_range_minus_joint_bp") not in ("", None) and
                     Fraction(r["price_in_range_minus_joint_bp"]) > 0 for r in tables["annual_limits"])
    return rf"""## Ценовой предел, резерв и шаг цены на сохраненных исполнениях

Какой запас до лимитов сохраняют записанные заявки при едином неблагоприятном смещении цены? Рассматриваем самостоятельные архивные счета США 2019, 2020 и 2021 годов на данных разработки. Из {stats['submissions']} подач собственная модельная цена и количество подтверждены записью у {observed}. Еще у {missing} подач нет такой записи, поэтому их ценовой предел UNKNOWN. Числа ниже относятся к зарегистрированным количествам каждой книги

### Точная граница с округлением

Пусть $C$ и $L$ - цена записанного исполнения и лимит в целых центах. Для покупки ценовой запас $g=L-C$, для продажи $g=C-L$. При положительном лимите продажи соблюдение $L$ сохраняет также положительность цены. При ставке $b$ б.п. неблагоприятная добавка составляет $n=\lceil Cb/10\,000\rceil$ центов. Условие $n\le g$ равносильно $Cb/10\,000\le g$, поскольку $g$ целое. Поэтому для этих исходных цен и лимитов непрерывный сдвиг и округленный дают одну включенную границу $10\,000g/C$. Первая недопустимая добавка составляет $g+1$ центов. Если у продажи с нулевым лимитом отдельно требовать строго положительную непрерывную цену, равенство областей по этому условию уже не следует. На принятом архиве лимиты положительны. [Границы отдельных подач](limits.csv)

У {cash_first} из девяти книг совместная граница наступает раньше ценовой даже после ограничения рабочей сетки сверху 200 б.п. В таблице показан исходный ценовой предел без отсечения. Совпадающие свидетели сохранены по отдельным ключам

{limits_table(tables['annual_limits'])}

{dated_example(tables)}

Цена проверяется на исполнении, деньги - на сигнале. Для B в 2021 ценовой предел находится выше 200 б.п., поэтому в исследуемом диапазоне ценового конфликта нет. Совместное условие все равно ограничено раньше. Суммы после нарушения или при неизвестном совместном допуске остаются арифметикой над старыми записями. [Ценовые и совместные пределы](annual_limits.csv), [первые ценовые конфликты](first_price_conflicts.csv)

### Сколько добавляет округление

Для подписанного количества $q$ и стороны $s$ ценовой расход раскладывается на $|q|Cb$ микро-USD без округления и $|q|(10\,000n-Cb)$ микро-USD от тика. Изменение комиссии равно $3qn$ микро-USD, поэтому у покупок оно положительно, у продаж отрицательно. Реализованные б.п. ценовой составляющей равны сумме округленного ценового расхода, умноженной на 10 000 и деленной на исходный исполненный номинал. Комиссия в это отношение не входит

При 10 б.п. в сумме по девяти отдельным книгам непрерывная ценовая часть равна {usd(ten['exact_price_micro'])} USD, шаг цены добавляет {usd(ten['tick_extra_micro'])} USD. Реализованная ценовая ставка составляет {show(ten['realized_price_bp'], 6)} б.п. На покупки изменение комиссии составляет {usd(ten['buy_fee_delta_micro'])} USD, на продажи {usd(ten['sell_fee_delta_micro'])} USD. Округление одной денежной суммы вверх до цента по каждой книге и году дает в сумме {usd(ten['one_sum_price_per_book_micro'], 4)} USD, округление на каждой акции дает {usd(ten['rounded_price_micro'], 4)} USD. Разница составляет {usd(ten['one_sum_gap_per_book_micro'], 4)} USD. Первая величина показывает эффект агрегирования, для проверки лимитов применяем шаг цены отдельной акции. [Разложение по годам, книгам и ставкам](costs.csv)

{group_table(tables['price_groups_10bp'])}

Группы включают левую границу. В группе до 20 USD записанных исполнений нет, ее удельные показатели UNKNOWN. В наблюдаемых группах доля тика в ценовом расходе уменьшается с уровнем цены, а вклад группы в общий тик дополнительно зависит от числа и количества сделок. [Группы по каждой книге и объединенная описательная таблица](price_groups_10bp.csv)

{pair_text(stats['example'])}

Выполнение двух необходимых ограничений относится к тем же сохраненным заявкам и условной кассе. Фактическое исполнение, расходуемость денег и последствия изменения портфельного решения остаются UNKNOWN. Расчет не измеряет стакан и не устанавливает сохранение лидерства на новом торговом пути
"""
