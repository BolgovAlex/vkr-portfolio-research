"""Вывод для ВКР по сопоставлениям на общем закрытии."""

from decimal import Decimal
from fractions import Fraction


NAMES = {"paths": "Новый путь к старому", "main_vs_old": "Основная отметка к старой", "cta_first_vs_old": "CTA-first к старой"}


def integer(n):
    return f"{n:,}".replace(",", " ")


def number(value, places=2):
    fraction = Fraction(value)
    decimal = Decimal(fraction.numerator) / Decimal(fraction.denominator)
    return f"{decimal:.{places}f}".replace(".", ",")


def _transfer_table(modes, totals):
    lines = [
        "| Вариант | Расхождения с выбранной общей отметкой | Исходные сравнения без новой оценки | Без отметки | Перенос UNKNOWN |",
        "|---|---:|---:|---:|---:|",
    ]
    for mode, title in (("main", "Основной"), ("cta_first", "CTA-first")):
        row = modes[mode]
        gone = row["share_original_comparisons_lost"] * 100
        fixed = row["share_differences_resolved"] * 100
        lines.append(
            f'| {title} | {row["resolved_different"]} / {totals["DIFFERENT"]} ({number(fixed)}%) '
            f'| {row["lost_comparable"]} / {integer(totals["DIFFERENT"] + totals["EQUAL"])} ({number(gone)}%) '
            f'| {row["missing_mark"]} | {row["transfer_unknown"]} |'
        )
    return "\n".join(lines)


def _threshold_table(comparisons):
    lines = [
        "| Сравнение | Сопоставимые пары | Ненулевые | Свыше 0,01 USD | Свыше 1 б.п. | Свыше 10 б.п. |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for mode, title in NAMES.items():
        metrics = comparisons[mode]
        cells = [title, *(integer(metrics[k]) for k in ("comparable", "changed", "above_cent", "above_1bp", "above_10bp"))]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _maxima_table(comparisons):
    lines = [
        "| Сравнение | Максимальное отклонение по модулю в USD | Максимальное отклонение по модулю в б.п. |",
        "|---|---|---|",
    ]
    for mode, title in NAMES.items():
        maxima = comparisons[mode]["maxima"]
        dollars, bp = maxima["delta_usd"], maxima["bp"]
        lines.append(
            f'| {title} | {number(dollars["delta_usd"])} USD, выпуск {dollars["issue"]}, {dollars["date"]} '
            f'| {number(bp["bp"], 4)} б.п., выпуск {bp["issue"]}, {bp["date"]} |'
        )
    return "\n".join(lines)


def section(data):
    size, original, modes = data["panel"]["shared"], data["original"], data["price_modes"]
    cases = data["corporate_cases"]
    split, dividend, unknown_unit = (
        data["examples"][kind] for kind in ("documented_split", "recorded_dividend", "price_known_unit_unknown")
    )
    thresholds = data["comparisons"]["paths"]["bins"]
    relative = next(r for r in thresholds if r["gt_1bp"] and not r["gt_cent"])
    dollar = next(r for r in thresholds if r["gt_cent"] and not r["gt_1bp"])
    main = modes["main"]
    return "\n\n".join([
        "# Переход на общем закрытии S04",
        f"""Проверены {integer(size)} общих закрытий по ключу «выпуск и сессия» на панели с первого сигнала {data["first_signal"]} до сессии {data["last_session"]}. На {integer(original["EQUAL"])} закрытиях исходные цены путей совпадали, на {original["DIFFERENT"]} различались, на {original["BOTH_MISSING"]} отсутствовали обе""",
        r"""Старый и новый пути упорядочены по дате сигнала. Для одной действующей акции исходная разность $\Delta=P_{\mathrm{new}}-P_{\mathrm{old}}$ измерена в USD. Относительная разность равна $10\,000\,\Delta/P_{\mathrm{old}}$ в базисных пунктах. У нее должен быть известный положительный знаменатель. Если доступны общая отметка $P$ и количество $n$ в действующей единице, оценка одного остатка при смене пути меняется на $nP-nP=0$. Разность новой отметки и прежней версии цены показывает пересмотр оценки на той же сессии""",
        _transfer_table(modes, original),
        f"""Основной вариант оставляет цену неопределенной на {main["missing_reasons"]["CTA_VS_PATH"]} закрытиях, где две исходные оценки совпали, но разошлись с CTA. На {main["missing_reasons"]["PATH_CONFLICT"]} закрытиях ни один вариант не разрешает конфликт двух путей. Еще на {main["missing_reasons"]["NO_MARK"]} закрытиях отсутствуют обе исходные цены и допустимая дополнительная отметка""",
        """## Разница в USD и базисных пунктах

Пороги применены строго к модулю разности. 0,01 USD и ровно 1 или 10 б.п. относятся к значениям на границе""",
        _threshold_table(data["comparisons"]),
        f"""Среди расхождений исходных путей на {relative["keys"]} закрытиях превышен только порог 1 б.п., на {dollar["keys"]} - только порог 0,01 USD. Для выпуска {relative["issue"]} ({relative["date"]}) разность {number(relative["delta_usd"])} USD составила {number(relative["bp"], 4)} б.п. Для выпуска {dollar["issue"]} ({dollar["date"]}) разность {number(dollar["delta_usd"])} USD составила {number(dollar["bp"], 4)} б.п. Знак в таблице максимумов сохранен""",
        _maxima_table(data["comparisons"]),
        f"""## Единица позиции и события

На {data["units"]["carry_unknown"]} общих закрытиях единица прежнего остатка осталась UNKNOWN. На {main["with_mark_unknown_unit"]} из них цена действующей акции известна. Например, на {unknown_unit["date"]} для выпуска {unknown_unit["issue"]} общая отметка {number(unknown_unit["common"])} USD доступна, а неизвестное преобразование оставляет перенос прежнего остатка открытым. При смене пути сохраняется ранее возникшая неопределенность единицы""",
        f"""На стыках найдено {cases["split_DOCUMENTED"]} документированных преобразования количества. Число преобразований с неопределенной единицей равно {cases["split_UNKNOWN"]}. Для выпуска {split["issue"]} ({split["date"]}) коэффициент {split["split_factor"]} указан в двух путях и относится к одному дроблению. Общая отметка составляет {number(split["common"])} USD за действующую акцию

Дивидендные события отмечены на {cases["dividend_RATE_RECORDED"] + cases["dividend_RATE_UNKNOWN"]} стыках. Ставка прежнего пути известна в {cases["dividend_RATE_RECORDED"]} случаях и UNKNOWN в {cases["dividend_RATE_UNKNOWN"]}. Для выпуска {dividend["issue"]} на {dividend["date"]} ставка {number(dividend["old_dividend_rate"])} USD относится к старым акциям на границе права. Покупка на этом же закрытии такого права не дает. Дивиденд остается отдельным требованием""",
        """## Границы

Расчеты относятся к одной действующей акции в ограниченной панели S04. Доступность исторической версии, исполнение и массовая связь с широким рынком остаются UNKNOWN. Рыночный прогон имеет статус STOP. На широком рынке пройдено 0 из 25 лет единого счета""",
    ]) + "\n"
