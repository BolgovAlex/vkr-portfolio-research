"""Раздел главы по воспроизводимым таблицам"""

from fractions import Fraction

from cost import BP, decimal


def shown(value, places=2):
    if value in ("", None):
        return "UNKNOWN"
    return decimal(Fraction(value), places).replace(".", ",")


def label(order):
    return order.replace(">", " > ").replace("=", " = ")


def annual_table(tables):
    by_key = {(r["year"], r["window"], r["pair"], r["axis"]): r for r in tables["axis_thresholds"]}
    lines = [
        "| Год | Пара | Порядок при нулевой доплате | Обе стороны, б.п. | Покупки, б.п. | Продажи, б.п. | Без записи, л./пр. |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for row in tables["panel"]:
        y, win, pair = row["year"], row["window"], row["pair"]
        if win != "YEAR":
            continue
        left, right = pair.split("-")
        sign = row["sign_at_zero"]
        relation = {"+": ">", "-": "<", "0": "="}.get(sign)
        baseline = f"{left} {relation} {right}" if relation else "UNKNOWN"
        values = []
        for axis in ("UNIFORM", "BUY_ONLY", "SELL_ONLY"):
            rule = by_key[y, win, pair, axis]
            if rule["crossing_q"]:
                values.append(shown(rule["crossing_bp"]))
            else:
                values.append("нет" if rule["status"] == "OK" else rule["status"])
        missing = [row["missing_left"], row["missing_right"]]
        missing = "/".join(str(v) if v is not None else "UNKNOWN" for v in missing)
        lines.append(f"| {y} | {pair} | {baseline} | {' | '.join(values)} | {missing} |")
    return "\n".join(lines)


def leader_table(tables):
    lines = [
        "| Окно | Год | Порядок при нулевой доплате | Все положительные точки равенства, б.п. | Лидер после последней точки | Верхняя граница, б.п. |",
        "|---|---|---|---|---|---:|",
    ]
    rows = tables["leader_regimes"]
    for win in ("YEAR", "CORE"):
        for year in ("2019", "2020", "2021"):
            group = [r for r in rows if r["window"] == win and r["year"] == year]
            if group[0]["kind"] != "POINT":
                lines.append(f"| {win} | {year} | {group[0]['kind']} | | | |")
                continue
            events = [f"{shown(r['lower_bp'])}: {label(r['ranking'])}" for r in group
                      if r["kind"] == "POINT" and Fraction(r["lower_q"]) > 0]
            max_rate = group[0]["capital_upper_q"]
            upper = shown(BP * Fraction(max_rate)) if max_rate else "без ограничения"
            lines.append(f"| {win} | {year} | {label(group[0]['ranking'])} | "
                         f"{', '.join(events) or 'нет'} | {label(group[-1]['leaders'])} | {upper} |")
    return "\n".join(lines)


def example(stats, tables):
    root = stats["most_sensitive_annual_uniform_pair"]
    if root is None:
        return "Положительная точка смены порядка на годовой сетке отсутствует среди доступных строк\n"
    year, win, pair = root["year"], root["window"], root["pair"]
    panel = next(r for r in tables["panel"] if (r["year"], r["window"], r["pair"]) == (year, win, pair))
    axes = {r["axis"]: r for r in tables["axis_thresholds"]
            if (r["year"], r["window"], r["pair"]) == (year, win, pair)}
    terms = next(r for r in tables["two_side_thresholds"]
                 if (r["year"], r["window"], r["pair"]) == (year, win, pair))
    date_max = max(tables["sensitive_dates"], key=lambda r: Fraction(r["nominal_gap_usd_exact"]))
    data = tables["sensitive_securities"]
    neg = min(data, key=lambda r: Fraction(r["nominal_gap_usd_exact"]))
    pos = max(data, key=lambda r: Fraction(r["nominal_gap_usd_exact"]))
    left, right = pair.split("-")
    tleft = shown(100 * Fraction(panel["turnover_left_q"]))
    tright = shown(100 * Fraction(panel["turnover_right_q"]))
    left_miss = sum(r["left_missing"] for r in data if r["side"] == "SELL")
    right_miss = sum(r["right_missing"] for r in data if r["side"] == "SELL")
    extra_buy = sum(Fraction(r["extra_expense_gap_usd_exact"]) for r in data if r["side"] == "BUY")
    extra_sell = sum(Fraction(r["extra_expense_gap_usd_exact"]) for r in data if r["side"] == "SELL")
    marginal = Fraction(panel["initial_left_usd"]) * Fraction(panel["delta_turnover_q"]) / BP
    return rf"""### Почему {pair} в {year} меняет порядок первым

За {panel['start']} - {panel['end']} чистый разрыв прибыли {pair} до новой доплаты равен {shown(panel['baseline_profit_gap_usd_exact'], 6)} USD. Оборот {left} составил {tleft}% начального капитала, у {right} - {tright}%. На каждый дополнительный общий б.п. расходы {left} относительно {right} увеличиваются на {shown(marginal, 4)} USD. При ставке {shown(root['crossing_bp'], 6)} б.п. ({shown(root['crossing_pct'], 6)}%) разность расходов полностью закрывает исходный разрыв. На покупки приходится {shown(extra_buy, 6)} USD этой разности, на продажи - {shown(extra_sell, 6)} USD

Для раздельных расходов уравнение имеет вид ${decimal(Fraction(terms['buy_slope_gap_q']), 9).rstrip('0').rstrip('.')}c_b + {decimal(Fraction(terms['sell_slope_gap_q']), 9).rstrip('0').rstrip('.')}c_s = {decimal(Fraction(terms['growth_gap_q']), 12).rstrip('0').rstrip('.')}$. Коэффициенты в таблице границ заданы точными дробями. При нулевой доплате на второй стороне достаточно {shown(axes['BUY_ONLY']['crossing_bp'], 6)} б.п. на покупки или {shown(axes['SELL_ONLY']['crossing_bp'], 6)} б.п. на продажи. Более низкий порог продаж следует из более высокого избытка относительного номинала этой стороны

| Разрез | Номинал {left} минус {right}, USD | Разность доплат при равенстве, USD | Без записи исполнения, {left}/{right} |
|---|---:|---:|---:|
| Наибольший вклад даты, {date_max['date']} | {shown(date_max['nominal_gap_usd_exact'])} | {shown(date_max['extra_expense_gap_usd_exact'])} | {date_max['left_missing']}/{date_max['right_missing']} |
| Наибольший положительный вклад выпуска, {pos['security']} {pos['side']} | {shown(pos['nominal_gap_usd_exact'])} | {shown(pos['extra_expense_gap_usd_exact'])} | {pos['left_missing']}/{pos['right_missing']} |
| Наибольший отрицательный вклад выпуска, {neg['security']} {neg['side']} | {shown(neg['nominal_gap_usd_exact'])} | {shown(neg['extra_expense_gap_usd_exact'])} | {neg['left_missing']}/{neg['right_missing']} |

У {left} {panel['missing_left']} подач без записи исполнения, в том числе {left_miss} продаж, у {right} {panel['missing_right']}, в том числе {right_miss} продаж. Разница номиналов посчитана только по записанным исполнениям, причина каждого пропуска остается неизвестной. Разрезы таблицы представляют один и тот же разрыв, поэтому между собой их не складываем. [Даты](sensitive_dates.csv), [выпуски и стороны](sensitive_securities.csv), [строки по датам и выпускам](sensitive_rows.csv), [пропуски](missing.csv)
"""


def section(stats, tables):
    missing_total = stats["submitted"] - stats["recorded"]
    years = ", ".join(f"{y} - {stats['missing_by_year'].get(y, 0)}" for y in ("2019", "2020", "2021"))
    sides = stats["missing_by_side"]
    events = {(r["year"], r["window"], r["top_ties"] or r["lower_rank_ties"]): r
              for r in tables["leader_regimes"] if r["kind"] == "POINT"}
    bh = events.get(("2020", "YEAR", "B-H"))
    bm = events.get(("2020", "YEAR", "B-M"))
    if bh and bm and all(r["status"] == "OK" for r in tables["panel"]):
        lead_shift = (
            f"В годовом окне 2020 B сохраняет превосходство над M до {shown(bm['lower_bp'])} б.п. "
            f"При {shown(bh['lower_bp'])} б.п. H уже сравнивается с B и дальше его опережает. "
            "При ставке равенства B и M лидирует H. В 2019 и 2021 B уступал обеим книгам уже до надбавки "
            "и при ее росте порядок сохранялся, пока капитал каждой книги был положителен"
            "\n\n"
            "В 2020 CORE два порога ниже, чем в YEAR. Первое закрытие с исполнениями входит только в YEAR "
            "и окно 0, а CORE считает оборот и рост от уже различающихся капиталов книг на этом закрытии. "
            "Оба изменения следует учитывать вместе"
        )
    else:
        lead_shift = "Состав лидеров и парные равенства приведены в таблице"
    return rf"""## При какой надбавке за исполнение меняется порядок трех книг

Для трех годовых стартов США 2019-2021 проверяем, выдерживает ли преимущество бустинга и Келли B над календарным Марковицем M рост издержек на сохраненных исполнениях. H использует исторический прогноз с Келли. Пара B-H описывает различие прогнозов внутри Келли, а пара H-M показывает разницу с Марковицем при историческом прогнозе. Эти пары помогают читать общий разрыв B-M. Причинный эффект метода из этих архивных сравнений установить нельзя

### Номинал и капитал на одной базе

Для окна $[a,b]$ рост книги $i$ равен $G_i=\mathrm{{NAV}}_i(b)/N_i$, где $N_i=\mathrm{{NAV}}_i(a)$. Учитываем записанные модельные исполнения с датой $a<d\le b$. $P_i$ - сумма номиналов покупок, $S_i$ - сумма абсолютных номиналов продаж, $T_i=(P_i+S_i)/N_i$. В YEAR $N_i=100\,000$ USD, в CORE и каждой части используется своя начальная оценка. Строки YEAR и CORE используют те же записи, что и части, поэтому счетчики полных окон и частей не суммируем

Номиналы, комиссии и счетчики разделены по дате, стороне и книге. Суммы сверены по каждому окну. Из {stats['submitted']} подач {stats['recorded']} имеют записанное модельное исполнение. Для {missing_total} подач его нет, по годам {years}, по сторонам покупки - {sides.get('BUY', 0)}, продажи - {sides.get('SELL', 0)}. Причины остаются UNKNOWN. При подтвержденном покрытии нулевой номинал означает отсутствие записанных исполнений. Если обязательная строка отсутствует, номинал получает статус UNKNOWN. [Сверка окон](window_costs.csv), [даты и стороны](batches.csv), [пропуски](missing.csv)

При дополнительной ставке $c$ на обе стороны $G_i(c)=G_i-cT_i$. Сохраненные комиссии уже учтены в конечной оценке. При равном старте $N$ разница чистой прибыли двух книг в USD равна $N[\Delta G-c\Delta T]$. При разных стартах равенство коэффициентов роста само по себе не означает равенства прибыли в USD

Для двух книг знак определяется линейной функцией $\Delta G-c\Delta T$. Если $\Delta T\ne0$, единственный кандидат - $c_*=\Delta G/\Delta T$. Точка допустима при $c_*\ge0$ и $G_i-c_*T_i>0$ у обеих книг. При нулевом обороте книга не ограничивает верх ставки. Иначе ее капитал положителен строго до $G_i/T_i$. Для трех книг берем минимум трех ограничений и проверяем все попарные корни на этой общей области. Между корнями знаки постоянны. На положительной области логарифм сохраняет тот же порядок

### Годовые пороги по обеим сторонам и по одной

{annual_table(tables)}

Здесь «нет» означает отсутствие допустимой точки равенства на данной оси. Ставки в главе округлены для чтения. Точные дроби и причины приведены в таблице осей. Статус LEADER_SWITCH означает смену порядка внутри пары, которая может произойти ниже лидера. TIE_AT_ZERO означает равенство при нулевой ставке. COINCIDENT означает равенство во всей допустимой области, PARALLEL_ORDER - постоянный строгий порядок при равных наклонах. NEGATIVE_CROSSING, AT_CAPITAL_LIMIT и ABOVE_CAPITAL_LIMIT исключают корень вне области, на ее верхней границе и выше нее соответственно. NO_POSITIVE_CAPITAL обозначает пустую область. UNKNOWN означает недостаток входных сведений для строки, STOP - противоречие входов. [Панель окон](panel.csv), [расчет по осям](axis_thresholds.csv)

### Смена лидера при единой ставке

{leader_table(tables)}

{lead_shift}. Порог капитала в последнем столбце исключен. [Точные точки и открытые интервалы](leader_regimes.csv)

### Раздельная доплата на покупках и продажах

Положим $U_i=P_i/N_i$, $V_i=S_i/N_i$. При доплатах $c_b,c_s\ge0$ разность роста равна $\Delta G-c_b\Delta U-c_s\Delta V$. Граница равенства задается $\Delta Uc_b+\Delta Vc_s=\Delta G$ и ограничена положительным капиталом обеих книг. Левая книга впереди при $\Delta Uc_b+\Delta Vc_s<\Delta G$, правая - при обратном строгом неравенстве. Нулевые различия по обеим сторонам дают постоянный порядок либо совпадение поверхностей. Таблица границ хранит точные коэффициенты, концы и включение границ отрезка, точку или луч, а также случаи пустой области или отсутствия допустимого равенства. [Двумерные границы](two_side_thresholds.csv)

{example(stats, tables)}
### Область применимости

Это условная чувствительность конечного капитала к дополнительному расходу на фиксированном записанном номинале. По таким записям неизвестны фактические цены исполнения, причины отсутствия записи, доступность денег и глубина стакана. Если меняются заявки или исполняемый объем, эти пороги требуется пересчитать на других входах. Три года разработки не устанавливают вероятность преимущества в будущем
"""
