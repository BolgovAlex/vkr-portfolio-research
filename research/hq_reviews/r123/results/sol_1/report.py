"""Фрагмент ВКР и привязка номинальных прав к источникам"""

from decimal import Decimal
from fractions import Fraction


def _usd(value):
    if value is None or value == "UNKNOWN":
        return "UNKNOWN"
    value = Decimal(str(value)) if isinstance(value, str) else Decimal(value.numerator) / Decimal(value.denominator)
    return format(value, ".2f").replace(".", ",")


def section(tables, result):
    findings, sources, _, rights, price = tables
    urls = {row["ref"]: row["url"] for row in sources}
    lines = [
        "# Как меняется учет трех дивидендных событий 2019 года",
        "",
        "Условия взяты из публикаций самих эмитентов и сопоставлены с выпуском и точным плановым днем "
        "из прежней датированной привязки R87. Состав и входящее количество каждой книги взяты из R122. "
        f'Связь PAY установлена для {result["matched_cases"]} случаев, начисление восстановлено для '
        f'{result["known_amounts"]} строк. Применение ставки и срока к модельному дню условно при '
        "непрерывности обыкновенного выпуска от привязки на сигнале до события. Биржевая дата ex остается UNKNOWN",
        "",
        "| Выпуск | День модели | Эмитент | Ставка, USD на акцию того дня | Дата фиксации | Плановый платеж |",
        "|---:|---|---|---:|---|---|",
    ]
    for row in findings:
        rate = _usd(Fraction(row["rate"])) if row["rate"] != "UNKNOWN" else "UNKNOWN"
        lines.append(
            f'| {row["issue"]} | {row["date"]} | {row["issuer"]} | {rate} | {row["record"]} | {row["due"]} |'
        )
    for row in findings:
        refs = row["refs"].split("|")
        proof = [f"[{row['issuer']}, условия события {row['date']}]({urls[ref]})" for ref in refs if ref in urls]
        if "sol_1-b" in refs and "sol_1-e" in urls:
            proof.append(f'[Карточка EDGAR]({urls["sol_1-e"]})')
        if proof:
            lines.extend(["", " ".join(proof)])
    if "sol_1-d" in urls:
        lines.extend([
            "",
            "В октябре 2020 года NEE разделила каждую обыкновенную акцию на четыре. Входящие количества "
            "2019 года относятся к прежней единице. "
            f'[Form 8-K о дроблении]({urls["sol_1-d"]})',
        ])
    lines.extend([
        "",
        "## Начисления на существующих позициях",
        "",
        "На каждый ключ приходится номинальное право в размере произведения входящих акций и "
        "ставки. Прежняя сумма UNKNOWN. Прирост известной части равен показанному начислению, "
        "а разность с неизвестным прежним начислением остается UNKNOWN",
        "",
        "| Книга | Выпуск | День модели | Акций до торгов | Прежнее начисление, USD | "
        "Установленное право, USD | Плановый платеж |",
        "|---|---:|---|---:|---:|---:|---|",
    ])
    for row in rights:
        lines.append(
            f'| {row["model"]} | {row["issue"]} | {row["date"]} | {row["prior"]} | '
            f'{_usd(row["old_accrued"])} | {_usd(row["accrued"])} | {row["due"]} |'
        )
    lines.extend([
        "",
        "## Знак изменения стоимости NEE 31.05.2019",
        "",
        "По отметкам R122 из задания цена меняется с 198,94 до 198,21 USD, "
        "разница составляет -0,73 USD на исходную акцию. Сравнение держит входящее количество фиксированным до торгов",
        "",
        "| Книга | Акций до торгов | Изменение цены, USD | Номинальное право, USD | Изменение с правом, USD |",
        "|---|---:|---:|---:|---:|",
    ])
    for row in price:
        lines.append(
            f'| {row["model"]} | {row["prior"]} | {_usd(row["price_change_usd"])} | '
            f'{_usd(row["nominal_right_usd"])} | {_usd(row["change_with_right_usd"])} |'
        )
    if price and all(row["price_change_sign"] == "NEGATIVE" and row["change_with_right_sign"] == "POSITIVE"
                     for row in price):
        lines.extend([
            "",
            "С номинальным правом 1,25 USD изменение равно +0,52 USD на акцию. "
            "У всех трех входящих позиций знак меняется с отрицательного на положительный. "
            "Ставка 1,25 USD на прежнюю акцию выражается как 0,3125 USD на акцию после дробления. "
            "Подстановка этой ставки к исходным акциям дала бы -0,4175 USD на акцию",
        ])
    lines.extend([
        "",
        "Программа передает строки findings в проверку привязки и пересчет ведомости "
        "требований на исходных остатках. Суммы учитываются по ключу права и плановому сроку "
        "до датированной записи о погашении. Эффект на свободную кассу равен нулю. "
        "Зачисление, расходуемость и историческая доступность сведений остаются UNKNOWN. "
        "Для подтверждения ex и факта зачисления нужны датированная запись основной площадки и проводка "
        "по счету держателя. "
        "Применение ретроспективное, новый прогон STOP",
        "",
    ])
    return "\n".join(lines)
