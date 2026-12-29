"""Раздел главы на тех же расчетных строках, что и таблицы"""

from decimal import Decimal


def usd(value, signed=False):
    if value is None:
        return "UNKNOWN"
    amount = Decimal(value) / 1_000_000
    return format(amount, "+.3f" if signed else ".3f").replace(".", ",")


def _table(header, rows):
    return ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * len(header)) + " |",
            *("| " + " | ".join(map(str, row)) + " |" for row in rows), ""]


def section(tables, errors):
    lines = [
        "## От начисления права к доступным деньгам", "",
        "Насколько учет одного остатка прав занижает сумму, которая еще недоступна для покупки? "
        "На двух учебных календарях США разделяем начисление на входящее количество, "
        "погашение на закрытии и допуск денег к использованию со следующего наблюдаемого открытия", "",
        "Пусть Eₜ - новые начисления, Pₜ - погашения, Rₜ - непогашенные права на закрытии. "
        "В каждом счете сверяем Rₜ = Rₜ₋₁ + Eₜ − Pₜ по выпуску и дате возникновения права. "
        "После закрытия и до следующего открытия еще недоступна сумма Uₜ = Rₜ + Pₜ. "
        "Платежи текущей сессии исключены из средств для покупок этой сессии и из кассы для сигнала на ее закрытии. "
        "При следующем открытии Pₜ становится допустимым источником средств. "
        "Доход входит в стоимость при начислении. При погашении та же сумма переходит из требований в кассу", "",
        "Кумулятивная сумма платежей, допущенных к открытию t, равна Aₜ = ∑_{s<t} Pₛ. "
        "Тогда Aₜ + Uₜ = ∑_{s≤t} Eₛ. При сравнении записей на общей сетке то же тождество "
        "выполняется для разностей. Остаток свободной кассы зависит также от проведенных трат и прочих поступлений", "",
        "В разложении изменения NAV вклад прав равен сумме ΔEₜ. Разность погашений показывает "
        "перенос денег между фазами и влияет на финансирование следующих покупок. "
        "Если новая цена меняет исполнение, к дате события может измениться входящее число акций "
        "и, при прежней ставке на акцию, сумма права", "",
    ]
    books = tables["baseline_books"]
    if books:
        lines.extend((
            "### Сохраненная учебная база", "",
            "H - Келли с историческим прогнозом, B - Келли с бустингом, M - календарный Марковиц. "
            "Пики получены статической сверкой остатков и погашений по всем сессиям каждой сохраненной книги. Все суммы в таблице в USD", "",
            *_table(("Год", "Книга", "Дата первого пика", "Максимум U",
                     "Погашено в дату пика", "Открыто в дату пика", "Открыто на конец года"),
                    ((r["year"], r["model"], r["peak_first_date"], *(usd(r[k]) for k in (
                        "peak_unavailable_micro", "paid_at_first_peak_micro",
                        "open_at_first_peak_micro", "end_open_micro"
                    ))) for r in books)),
        ))
        high = max(books, key=lambda row: row["peak_unavailable_micro"])
        high_h = high["peak_unavailable_micro"]
        lines.extend((
            f"Наибольший наблюдаемый пик - {usd(high_h)} USD в книге {high['model']} "
            f"{high['year']} года на {high['peak_first_date']}. Из них "
            f"{usd(high['paid_at_first_peak_micro'])} USD уже погашены к закрытию, "
            f"{usd(high['open_at_first_peak_micro'])} USD остаются требованиями. "
            f"Учет одного остатка R в эту дату упускает {usd(high['paid_at_first_peak_micro'])} USD, "
            "которые станут доступны со следующего наблюдаемого открытия", "",
        ))
    claims = tables["baseline_claims"]
    initial = [r for r in claims if r["security_id"] == "CUSIP.ZZ0000016" and r["origin"][5:7] == "01"]
    if initial:
        lines.extend((
            "Право по ZZ0000016 начислено на закрытии январского сигнала. "
            "Из права к этому сигналу доступно 0 USD. Первое возможное использование на сигнале "
            "определено отдельно от открытия доступности", "",
            *_table(("Год", "Книга", "Право, USD", "Дата начисления и сигнала",
                     "Погашено на закрытии", "Доступно с открытия", "Первый допустимый сигнал", "Дней между сигналами"),
                    ((c["year"], c["model"], usd(c["amount_micro"]), c["origin"], c["pay_close"],
                      c["available_open"] or "UNKNOWN", c["first_eligible_signal"] or "UNKNOWN",
                      c["next_to_eligible_signal_days"] if c["next_to_eligible_signal_days"] is not None else "UNKNOWN")
                     for c in initial)),
        ))
    zero = next((r for r in claims if r["model"] == "B" and r["amount_micro"] == 0), None)
    if zero is not None:
        n = {book["year"]: book["zero_claims"] for book in books if book["model"] == "B"}
        lines.extend((
            f"В книге B на {zero['origin']} у {zero['security_id'].removeprefix('CUSIP.')} присутствует "
            "отдельная запись начисления на 0 USD. Нулевая сумма сохраняет ключ события. "
            "Число известных нулевых прав в B по годам - "
            + ", ".join(f"{n[year]} за {year} год" for year in sorted(n)), "",
        ))
    tail = [r for r in claims if r["amount_micro"] > 0 and r["available_open"] is None]
    if tail:
        lines.extend((
            f"У {len(tail)} положительных прав осталось открытым первое использование после последнего "
            "подтвержденного закрытия. Для каждой такой записи срок оставлен UNKNOWN. "
            "Граница наблюдения - последнее подтвержденное закрытие", "",
        ))

    examples = {r["case"]: r for r in tables["isolated_summary"]}
    if examples:
        lines.extend((
            "### Изолированные проверки парного разбора", "",
            "Знаки разностей заданы как измененная книга минус базовая. "
            "Начисления и погашения суммируются по общему префиксу, открытый остаток берется на его конце. "
            "Первые даты денежного расхождения и изменения состава сохраняются раздельно", "",
        ))
    if "EQUAL_SUM_DIFFERENT_COMPOSITION" in examples:
        name = "EQUAL_SUM_DIFFERENT_COMPOSITION"
        r = examples[name]
        rows = [d for d in tables["isolated_days"] if d["case"] == name]
        earning = next(d for d in rows if d["base_earned_micro"] > 0)
        lines.extend((
            f"- H. На {r['first_earned_composition_date']} обе версии начислили "
            f"{usd(earning['base_earned_micro'])} USD, распределив их по разным ключам. "
            "Состав разошелся при нулевых денежных разностях начисления, погашения и остатка",
        ))
    if "ABSENT_RIGHT_AND_KNOWN_ZERO" in examples:
        r = examples["ABSENT_RIGHT_AND_KNOWN_ZERO"]
        lines.extend((
            f"- B. Одна версия содержит положительное право и запись с нулевой суммой. "
            "Во второй версии оба ключа отсутствуют. "
            f"Разности начислений и погашений составили по {usd(r['earned_diff_micro'], True)} USD, "
            "а конечный непогашенный остаток совпал",
        ))
    if "PAID_AT_LAST_CLOSE" in examples:
        r = examples["PAID_AT_LAST_CLOSE"]
        c = next(k for k in tables["isolated_claims"] if k["case"] == r["case"])
        lines.extend((
            f"- M. Выплата {usd(c['base_amount_micro'])} USD перенесена с {c['base_pay_close']} "
            f"на последнее закрытие {c['changed_pay_close']}. Начисленная и погашенная суммы совпали. "
            f"К концу префикса к использованию было допущено на "
            f"{usd(-r['cumulative_released_diff_micro'])} USD меньше. "
            f"Первое наблюдаемое расхождение доступных денег датировано {r['first_released_date']}, "
            "дата доступности после последнего закрытия остается UNKNOWN",
        ))
    if examples:
        lines.append("")
    lines.extend((
        "Эти примеры проверяют арифметику прав на независимых учебных журналах. "
        "Эффект новых цен исполнения на следующие решения и денежные требования будет известен после "
        "единой сборки трех моделей. Фактическое зачисление, расходуемость и годовой рыночный риск остаются UNKNOWN", "",
    ))
    if books:
        lines.extend(("[Шесть книг и пики недоступных прав](baseline_books.csv)", ""))
    if claims:
        lines.extend(("[Учебные начисления и даты доступности по каждому ключу](baseline_claims.csv)", ""))
    if examples:
        lines.extend(("[Проверки денежных и составных расхождений](isolated_summary.csv)", ""))
    if errors:
        lines.extend(("### Открытые проверки", "",
                      *(f"- {error['status']} - {key}" for key, error in errors.items()), ""))
    return "\n".join(lines)
