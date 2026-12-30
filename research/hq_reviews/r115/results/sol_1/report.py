"""Фрагмент ВКР об условных правах по известным коэффициентам."""


CBE = "GAP|CBE-201211|2012-11-30|CONVERSION"
MBNA = "TERMS|CUSIP.55262L100|2006-01-01|CONVERSION"
UNOCAL = "TERMS|CUSIP.915289102|2005-08-10|CONVERSION"
SEARS = "TERMS|CUSIP.812387108|2005-03-24|CONVERSION"
EXAMPLES = (
    (CBE, "ordinary", "CBE"),
    (UNOCAL, "default_or_mixed", "Unocal, смешанный вариант"),
    (UNOCAL, "valid_cash_election", "Unocal, выбор денег"),
    (UNOCAL, "valid_stock_election", "Unocal, выбор акций"),
    (MBNA, "ordinary", "MBNA"),
)


def integer(n):
    return f"{n:,}".replace(",", " ")


def _examples_table(branches):
    lines = [
        "| Событие и ветвь | Коэффициент | Пакет без дроби | Максимальная дробь | Первое количество с максимумом |",
        "|---|---:|---:|---:|---:|",
    ]
    for event_id, branch, title in EXAMPLES:
        row = branches[event_id, branch]
        lines.append(
            f'| {title} | {row["ratio"]} | {integer(row["block"])} | {row["max_fraction"]} '
            f'| {integer(row["first_max_quantity"])} |'
        )
    return "\n".join(lines)


def section(data):
    from api import exchange

    branches = {(r["event_id"], r["branch"]): r for r in data["branches"]}
    events = {r["event_id"]: r for r in data["events"]}
    gap, terms = (data["by_series"][series] for series in ("GAP", "TERMS"))
    common = events[UNOCAL]["minimum_all_branches"]
    unocal = [
        exchange({"kind": "CONVERSION", "ratio": str(branches[event, branch]["ratio"])}, common)["whole"]
        for event, branch, _ in EXAMPLES if event == UNOCAL
    ]
    cbe = branches[CBE, "ordinary"]
    cbe_row = {"kind": "CONVERSION", "ratio": str(cbe["ratio"])}
    before, exact, after = (exchange(cbe_row, cbe["block"] + k) for k in (-1, 0, 1))
    return "\n\n".join([
        "# Целое и дробное право на преемника",
        f"""В серии GAP у {gap["positive_rates"]} ветвей задан положительный коэффициент акций, у {gap["zero_rates"]} - явный ноль, у {gap["unknown_rates"]} коэффициент неизвестен. Для TERMS соответствующие числа составляют {terms["positive_rates"]}, {terms["zero_rates"]} и {terms["unknown_rates"]}. Две серии относятся к разным ключам учета. Расчет условен для конкретной ветви и остатка на границе права""",
        r"""Пусть коэффициент преобразования равен несократимой дроби $a/b>0$, а $n$ - целое число старых акций на границе права. Целое право равно $\lfloor na/b\rfloor$, дробное равно $(na\bmod b)/b$. Из взаимной простоты $a$ и $b$ следует, что дробь исчезает ровно при $b\mid n$. При $b>1$ умножение на $a$ переставляет остатки по модулю $b$. Максимальная дробь равна $(b-1)/b$, а первое количество, дающее этот максимум, равно $-a^{-1}\bmod b$. Модульная обратная позволяет найти это количество без перебора. При целой ставке дробь всегда равна нулю. Явная нулевая ставка дает нулевое право при любом остатке, а поле block для нее отсутствует""",
        _examples_table(branches),
        f"""У CBE на {integer(cbe["block"] - 1)} старых акциях дробь равна {before["fraction"]}. На {integer(cbe["block"])} возникает целое право на {integer(exact["whole"])} акций ETN, а при добавлении одной старой акции дробь равна {after["fraction"]}. Таблица соседних количеств также проверяет достижение максимума и обе его стороны""",
        f"""Если выбор владельца неизвестен, общий пакет без дроби равен НОК знаменателей известных положительных ставок при полной записи ветвей. Для Unocal знаменатели 500, 100 000 000 и 100 дают минимальный пакет {integer(common)}. При этом пакет дает разные целые права на CVX в зависимости от ветви, соответственно {integer(unocal[0])}, {integer(unocal[1])} или {integer(unocal[2])} акций. У Sears две известные денежные ветви дают ноль акций, а для ветви выбора акций требуется точное индивидуальное распределение. Поэтому гарантия общего пакета для Sears остается UNKNOWN. У трех переходов площадки GAP условия преобразования также остаются UNKNOWN""",
        """При положительной дроби отсутствие ставки ее выкупа оставляет неизвестной сумму денег за эту дробь. Целая часть и сама дробь при известном остатке и коэффициенте сохраняются. При нулевой дроби ставка выкупа для этой части расчета не нужна. Факт принадлежности права конкретному счету, перевод денег и поставка акций остаются UNKNOWN. Рыночный прогон имеет статус STOP""",
    ]) + "\n"
