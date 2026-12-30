"""Фрагмент рукописи по опубликованным блокам TEST."""

from fractions import Fraction


MODELS = ("H", "B", "M")


def num(value, digits=2):
    return f"{float(value):,.{digits}f}".replace(",", " ").replace(".", ",")


def usd(micro, digits=2):
    return num(Fraction(micro, 1_000_000), digits)


def pct(ratio, digits=2):
    return num(ratio * 100, digits)


def chains_table(chains):
    lines = [
        "| Счет | Конечный NAV, USD | Лог. рост | Средний оборот блока, % | Допуск покупок | Макс. просадка, % | Пик / дно просадки |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for model, x in chains.items():
        lines.append(
            f'| {model} | {usd(x["end_nav"])} | {num(x["log_growth"], 6)} | {pct(x["mean_block_turnover"])} '
            f'| {x["admitted_steps"]} / {x["steps"]} ({pct(x["admitted_share"])}%) | {pct(x["max_drawdown"], 4)} '
            f'| {x["peak_step"]} / {x["trough_step"]} |'
        )
    return "\n".join(lines)


def costs_table(chains):
    lines = [
        "| Счет | Оборот, USD | Комиссия, USD | Проскальзывание к сигналу, USD | Суммарные издержки, USD |",
        "|---|---:|---:|---:|---:|",
    ]
    for model, row in chains.items():
        lines.append(
            f'| {model} | {usd(row["gross"])} | {usd(row["fee"])} | {usd(row["slippage"])} | {usd(row["economic_cost"])} |'
        )
    return "\n".join(lines)


def tails_table(tails):
    index = {(row["model"], row["reference"]): row for row in tails}
    lines = [
        "| Чьи пять худших блоков | Блоки по убыванию потери | Средняя потеря H, % | Сумма H, USD | Средняя потеря B, % | Сумма B, USD | Средняя потеря M, % | Сумма M, USD |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for reference in MODELS:
        fitted = index[reference, reference]
        cells = [reference, fitted["blocks"].replace(",", ", ")]
        for model in MODELS:
            row = index[model, reference]
            cells.extend((pct(row["mean_loss"]), usd(row["loss_sum_micro"])))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def tail_effects_table(rows):
    lines = [
        "| Первый минус второй счет | Общие худшие блоки | На собственных, п.п. | На пяти блоках первого, п.п. | Вклад замены набора у второго, п.п. | На пяти блоках второго, п.п. |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            f'| {row["first"]} минус {row["second"]} | {row["common_count"]} | {pct(row["own_difference"] / 5)} '
            f'| {pct(row["same_first_set"] / 5)} | {pct(row["change_second_set"] / 5)} | {pct(row["same_second_set"] / 5)} |'
        )
    return "\n".join(lines)


def limits_table(rows):
    table = {(r["model"], r["stage"]): r for r in rows if r["gate"] == "ALL"}
    lines = [
        "| Счет | До сделки | После сделок до прав | После прав | На закрытии |",
        "|---|---:|---:|---:|---:|",
    ]
    for model in MODELS:
        cells = [model]
        for stage in ("old", "before_rights", "trade", "close"):
            row = table[model, stage]
            cells.append(f'{row["over_80"]} / {row["over_10"]} / {row["over_any"]}')
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def refuses_table(chains):
    lines = [
        "| Счет | Отказ обязательной продажи, шаги | Без гарантии, шаги | Отказы по цене, покупки / продажи | Несостоявшиеся полные выходы, строки | Допуск без исполненной покупки, шаги |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for model, row in chains.items():
        lines.append(
            f'| {model} | {row["gates"]["SALE_FAILED"]} | {row["gates"]["NO_GUARANTEE"]} '
            f'| {row["buy_refusals"]} / {row["sale_refusals"]} | {row["retained_exit_names"]} '
            f'| {row["admitted_without_buy"]} |'
        )
    return "\n".join(lines)


def section(data):
    chains, counts = data["chains"], data["stage_counts"]
    h, b, m = (chains[model] for model in MODELS)
    step = data["first_differences"]["target"]["step"]
    blocks = h["blocks"]
    money = {r["model"]: r for r in data["first_money"] if r["step"] == step}
    orders = {model: [r for r in data["first_orders"] if r["step"] == step and r["model"] == model] for model in ("H", "M")}
    example = [next(r for r in orders[model] if r["key"] == data["first_differences"]["target"]["key"]) for model in ("H", "M")]
    h0, m0 = money["H"], money["M"]
    th, tm = (Fraction(10_000 * sum(r["target"] * r["mark"] for r in orders[k]), money[k]["nav"]) for k in ("H", "M"))
    found = {r["model"]: r for r in counts if r["gate"] == "ADMITTED" and r["stage"] == "close"}
    next_step = data["first_differences"]["nav"]["step"]
    h_tail = next(r for r in data["tails"] if (r["model"], r["reference"]) == ("H", "H"))
    m_tail = next(r for r in data["tails"] if (r["model"], r["reference"]) == ("M", "M"))
    rights_restored = next(r["restored_any"] for r in counts if (r["model"], r["gate"], r["stage"]) == ("H", "ALL", "trade"))
    d0 = m0["nav_after"] - h0["nav_after"]
    return "\n\n".join([
        "# Состав, оборот и потери на вымышленной ленте TEST",
        f"""Три счета начинают со {usd(h["start_nav"], 0)} USD на шаге 71 и проходят {h["steps"]} переходов без сброса капитала. H и M выбирают одни восемь выпусков на всех {data["same_h_m_selection_steps"]} шагах. Правила долей Келли и Марковица порождают разные целые цели и подачу, поэтому наборы положительных остатков после сделки совпали только на {data["same_h_m_holdings_steps"]} шагах. У B правило долей такое же, как у H, а состав определяется другим прогнозом. Из {b["steps"]} шагов пересечение восьмерок B и H было пустым на {data["overlap_h_b"][0]}. После первого расхождения сравниваются собственные состояния счетов, а разность итогов включает последующие изменения позиций, допуски, исполнения и права""",
        r"""## Сравнение цепочек и блоков

Для блока из 12 переходов потеря равна $1-V_{\mathrm{end}}/V_{\mathrm{start}}$. Оборот равен сумме абсолютных стоимостей исполненных сделок $\sum G_t$, деленной на средний NAV перед решениями $\sum V_t/12$. В таблице приведено среднее из 44 таких отношений. Логарифмический рост равен $\ln(V_{\mathrm{end}}/V_{\mathrm{start}})$. Максимальная просадка использует текущий максимум NAV, включая стартовую стоимость до первой сделки, и последующие NAV закрытий. Доля допуска равна числу шагов ADMITTED, деленному на число переходов""",
        chains_table(chains),
        costs_table(chains),
        f"""Комиссии включены один раз. Проскальзывание имеет знак относительно сигнальной отметки. У H и M улучшение цены исполнения на TEST по сумме превысило комиссии. По всей цепочке M закончил на {usd(m["end_nav"] - h["end_nav"])} USD выше H. В денежном разложении M минус H вклад переоценки составляет {usd(m["revaluation"] - h["revaluation"])} USD, вклад знаковой разности проскальзывания {usd(h["slippage"] - m["slippage"])} USD, вклад комиссии {usd(h["fee"] - m["fee"])} USD, вклад начисленных прав {usd(m["earned"] - h["earned"])} USD. Эти компоненты получены по фактическим остаткам каждого условного счета""",
        f"""## Пять худших блоков

Для каждого счета из {blocks} блоков выбраны пять с наибольшей знаковой потерей, при равенстве берется более ранний блок. Средняя потеря делит сумму пяти относительных потерь на пять. Денежная сумма складывает $V_{{\\mathrm{{start}}}}-V_{{\\mathrm{{end}}}}$ по этим же пяти блокам. Отрицательная потеря означает рост. У B все {blocks} блоков дали рост, поэтому его худшие пять тоже имеют отрицательные потери""",
        tails_table(data["tails"]),
        f"""В собственных худших блоках H потерял в среднем {pct(h_tail["mean_loss"])}% против {pct(m_tail["mean_loss"])}% у M. Денежные суммы равны {usd(h_tail["loss_sum_micro"])} USD и {usd(m_tail["loss_sum_micro"])} USD соответственно. Долларовые и относительные итоги по-разному учитывают исходный капитал каждого блока

Пусть $T(P,S)$ - средняя потеря счета $P$ на пяти блоках $S$. Для счетов $P,Q$ разность на собственных пятерках равна $[T(P,S_P)-T(Q,S_P)]+[T(Q,S_P)-T(Q,S_Q)]$. Первая скобка сравнивает счета на одних блоках, вторая измеряет замену пятерки у второго счета. Таблица показывает также сравнение обоих счетов на пятерке второго""",
        tail_effects_table(data["tail_pairs"]),
        """Для H и M общие худшие блоки - 15 и 43. На пятерке H средняя потеря H выше, на пятерке M она ниже. Сопоставление на одних блоках поэтому существенно для вывода о потерях""",
        f"""## Первое расхождение H и M

На шаге {step} исходный NAV совпадал. Первые различия целевой, исходной, условной, фактически поданной и исполненной величин относятся к этому шагу. Например, у {example[0]["key"]} H задал и купил {example[0]["filled"]} акцию, M задал и купил {example[1]["filled"]} акцию. Стоимость восьми целевых лотов по отметкам составляла {pct(th, 4)}% исходного NAV у H и {pct(tm, 4)}% у M. Защита лимитов сократила покупки H до {h0["buy_orders"]} строк, у M прошло {m0["buy_orders"]} строк. На примере {example[0]["key"]} цена исполнения у обоих равна {num(Fraction(example[0]["price"], 100))} USD, списания с комиссией равны {usd(example[0]["paid"], 6)} USD и {usd(example[1]["paid"], 6)} USD

У H NAV закрытия равен {usd(h0["nav_after"], 6)} USD, у M - {usd(m0["nav_after"], 6)} USD. Разность M минус H составляет {usd(d0, 6)} USD. Она складывается из {usd(m0["revaluation"] - h0["revaluation"], 6)} USD переоценки, {usd(h0["slippage"] - m0["slippage"], 6)} USD вклада проскальзывания, {usd(h0["fee"] - m0["fee"], 6)} USD вклада комиссии и {usd(m0["earned"] - h0["earned"], 6)} USD прав. Этот разрыв переносится в начальный NAV на шаге {next_step}""",
        """## Отказы и превышения по стадиям

В ячейках указано число шагов с превышением общего лимита 80%, индивидуального 10% и любого из двух. Нулевой запас допустим. Любое превышение считается один раз, даже если нарушены оба лимита""",
        limits_table(counts),
        refuses_table(chains),
        f"""На всех шагах ADMITTED фактические запасы сразу после сделок по сигнальным отметкам достигли расчетных гарантий. На закрытии в тех же допущенных шагах нарушения возникли у H в {found["H"]["over_any"]} из {h["admitted_steps"]} случаев, у B в {found["B"]["over_any"]} из {b["admitted_steps"]}, у M в {found["M"]["over_any"]} из {m["admitted_steps"]}. Добавление прав по тем же отметкам восстановило соблюдение обоих ограничений у H на {rights_restored} шагах. Отказ обязательной продажи блокирует покупки, состоявшиеся продажи сохраняются. Обязательной является вся заявленная строка продажи, которая может уменьшать позицию частично. NO_GUARANTEE сохраняет исходные продажи при защитном STOP покупок""",
        """## Область применимости

Расчеты относятся к одной детерминированной ленте TEST с условными ценами и сроками. Корректность перевода требований, денежных остатков и лимитов проверена по сохраненным строкам. Рыночный прогон имеет статус STOP. Доходность рынка и годовой риск М04 остаются UNKNOWN. Сорок четыре условных блока описывают эту ленту""",
    ]) + "\n"
