"""Численный раздел ВКР из открытых сравнений"""

CONTEXT = {"strict": "До 28.06.2019", "late": "Поздняя часть", "full": "Все окно"}
WEIGHT = {"equal": "Все бумаги", "h_buys": "Покупки H"}


def decimal(number, digits=6):
    return "UNKNOWN" if number is None else f"{number:.{digits}f}".replace(".", ",")


def difference(left, right):
    return None if left is None or right is None else left - right


def table(head, rows):
    def line(items):
        return "| " + " | ".join(map(str, items)) + " |"

    return "\n".join((line(head), line(["---"] * len(head)), *(line(row) for row in rows)))


def bound(low, high):
    return "UNKNOWN" if low is None or high is None else f"[{decimal(low)}; {decimal(high)}]"


def change(row):
    if row["delta"] is not None:
        return decimal(row["delta"])
    if row["disclosure_lower"] is not None:
        return f"[{decimal(row['disclosure_lower'], 3)}; {decimal(row['disclosure_upper'], 3)})"
    return "UNKNOWN"


def main_brier(rows):
    return table(
        ("Календарь", "Вес", "Месяцы", "Строки", "Только волатильность", "Стаж и волатильность", "Полный logit", "Группы стажа"),
        ([CONTEXT[r["period"]], WEIGHT[r["weight"]], r["days"], r["rows"],
          *(decimal(r[k]) for k in ("vol_only", "age_vol", "logit", "tenure"))]
         for r in rows if r["sample"] == "all"),
    )


def main_intervals(rows):
    return table(
        ("Вес", "Модель слева", "Контроль справа", "Месяцы", "Разность", "Описательный 95% интервал"),
        ([WEIGHT[r["weight"]], r["left"], r["right"], r["days"], change(r), bound(r["ci_low"], r["ci_high"])]
         for r in rows if (r["period"], r["sample"], r["block"]) == ("strict", "all", 6)),
    )


def diagnostic(rows):
    return table(
        ("Календарь", "Вес", "Месяцы", "Logit минус age_vol", "Блок 6, 95% интервал"),
        ([CONTEXT[r["period"]], WEIGHT[r["weight"]], r["days"], change(r), bound(r["ci_low"], r["ci_high"])]
         for r in rows if (r["sample"], r["block"], r["left"], r["right"]) == ("next_ready", 6, "logit", "age_vol")),
    )


def auc_table(rows):
    return table(
        ("Календарь", "Месяцы с двумя классами", "Пар", "Все вышли", "Все остались",
         "Только волатильность", "Стаж и волатильность", "Полный logit", "Группы стажа"),
        ([CONTEXT[r["period"]], r["auc_days"], r["pairs"], r["all_lost_days"], r["all_stay_days"],
          *(decimal(r[k], 4) for k in ("vol_only", "age_vol", "logit", "tenure"))] for r in rows),
    )


def components(rows):
    return table(
        ("Вес", "Разность калибровки", "Разность разрешения", "Разность внутри интервалов", "Разность Брайера"),
        ([WEIGHT[r["weight"]], *(decimal(r[k]) for k in ("reliability", "resolution", "within_bin", "brier"))]
         for r in rows if (r["period"], r["model"]) == ("strict", "logit_minus_age_vol")),
    )


def conclusions(summary):
    strict = next(r for r in summary["brier"] if (r["period"], r["sample"], r["weight"]) == ("strict", "all", "equal"))
    buys = next(r for r in summary["brier"] if (r["period"], r["sample"], r["weight"]) == ("strict", "all", "h_buys"))
    auc = next(r for r in summary["auc"] if r["period"] == "strict")
    first = (
        f"На {strict['days']} строгих месяцах Брайер полного logit равен {decimal(strict['logit'])}. "
        f"Разность со стажем и волатильностью {decimal(difference(strict['logit'], strict['age_vol']))}, "
        f"с одной волатильностью {decimal(difference(strict['logit'], strict['vol_only']))}. "
        f"На покупках H разность с age_vol {decimal(difference(buys['logit'], buys['age_vol']))}"
    )
    age_gain = difference(strict["vol_only"], strict["age_vol"])
    full_gain = difference(strict["vol_only"], strict["logit"])
    if age_gain is not None and full_gain is not None and 0 < age_gain < full_gain:
        first += f". Добавление стажа уже дает {decimal(age_gain)} из {decimal(full_gain)} снижения ошибки по всей корзине"
    pair = next(
        r for r in summary["intervals"]
        if (r["period"], r["sample"], r["weight"], r["left"], r["right"], r["block"])
        == ("strict", "all", "equal", "logit", "age_vol", 6)
    )
    buy_pair = next(
        r for r in summary["intervals"]
        if (r["period"], r["sample"], r["weight"], r["left"], r["right"], r["block"])
        == ("strict", "all", "h_buys", "logit", "age_vol", 6)
    )
    if pair["ci_high"] is None:
        result = "Добавочное качество полной модели на строгом участке остается UNKNOWN"
    elif pair["ci_high"] < 0:
        result = "На строгом участке полный прогноз улучшает Брайер относительно age_vol, весь описательный интервал ниже нуля"
    elif pair["ci_low"] > 0:
        result = "На строгом участке age_vol дает меньший Брайер, весь описательный интервал разности выше нуля"
    else:
        result = "Описательный интервал разности с age_vol включает ноль. Добавочная польза полной спецификации остается неустановленной"
    ranking = difference(auc["logit"], auc["age_vol"])
    result += f". Разность AUC внутри корзины равна {decimal(ranking, 4)}"
    if buy_pair["ci_low"] is not None and buy_pair["ci_low"] <= 0 <= buy_pair["ci_high"]:
        result += f". На покупках H интервал {bound(buy_pair['ci_low'], buy_pair['ci_high'])} включает ноль"
    return first, result


def component_reading(rows):
    entry = next((
        row for row in rows
        if (row["period"], row["weight"], row["model"], row["status"])
        == ("strict", "equal", "logit_minus_age_vol", "OK")
    ), None)
    if entry is None:
        return "Объяснение разности на строгом участке остается UNKNOWN"
    terms = {"reliability": "калибровка", "resolution": "разрешение групп", "within_bin": "остаток внутри интервалов"}
    largest = terms[max(terms, key=lambda key: abs(entry[key]))]
    effect = "ухудшилась" if entry["reliability"] > 0 else "улучшилась" if entry["reliability"] < 0 else "совпала"
    return (
        f"У полного logit изменение ошибки калибровки равно {decimal(entry['reliability'])}, "
        f"изменение разрешения групп {decimal(entry['resolution'])}, остатка внутри интервалов "
        f"{decimal(entry['within_bin'])}. Главная составляющая по модулю - {largest}. "
        f"Калибровка по этим интервалам {effect}"
    )


def section(summary):
    scope, coverage, prefix = summary["scope"], summary["coverage"], summary["prefix_check"]
    refusals = next(r["next_refused_days"] for r in summary["auc"] if r["period"] == "strict")
    first, conclusion = conclusions(summary)
    prefix_text = (
        f"Физическое отсечение потока на 28.06.2019 сохранило прогнозы в {prefix['forecast_dates_identical']} датах"
        if prefix["status"] == "OK" else f"Проверка префикса {prefix['status']}"
    )
    stop = "\n\nПричины частичной сдачи записаны в поле stops сводки. [Сводка](summary.json)" if summary["stops"] else ""
    return f"""# Что добавляют признаки к волатильности и стажу

{first}

Объект прогноза - отсутствие прямой связи бумаги со следующим набором. При отказе всей следующей корзины исход равен единице для каждой ее предшествующей метки. Такой выход включает смену отобранного набора и пробелы сопоставления, поэтому делистинг по нему неизвестен. Из {scope['signals']} сигналов допущены {scope['ready']}, в строгой части {scope['strict_ready']} из {scope['strict_signals']}. По допуску прогноза связи проверены {scope['strict_link_ok']} строгих дат. В последнем сигнале {coverage['censored_rows']} строк с исходом UNKNOWN. {prefix_text}

## Точность вероятностей

{main_brier(summary['brier'])}

Месячный Брайер - средний квадрат ошибки вероятности. При весе «Все бумаги» делитель равен размеру исходной корзины. При весе «Покупки H» веса пропорциональны положительным разностям целевой и входящей долей на сохраненном состоянии H. В знаменателе сумма положительных покупок этого месяца. Каждый пригодный месяц имеет вес один в обоих расчетах. Все четыре варианта оцениваются на общих парах

{main_intervals(summary['intervals'])}

Отрицательная разность соответствует меньшей ошибке левой модели. Интервалы построены по 10 000 круговым блоковым повторам на календаре, с расчетом среднего только по известным парам каждого повтора. Размер основного блока шесть месяцев, контрольные длины три и двенадцать приведены вместе со всеми окнами. Эти интервалы описывают данные разработки. [Все парные интервалы](brier_intervals.csv)

## Проверка без общего отказа

{diagnostic(summary['intervals'])}

Здесь сохранены исходные вероятности. Число исключенных месяцев общего отказа на строгом участке равно {refusals}. Для редкого исключения разность опубликована с шагом 0,001, границы 95% интервала округлены наружу. Такая точность защищает малую группу при вычитании из результата на полном знаменателе

## Различение и калибровка

{auc_table(summary['auc'])}

В AUC один месяц имеет вес один. Внутри месяца считается доля пар, где бумага без следующей связи получила большую вероятность выхода, с весом 0,5 за равенство. При одном классе пар нет. Счетчики таких месяцев сохранены. Общий отказ входит в Брайер и в число месяцев со всеми выходами

{components(summary['decomposition'])}

Разложение сравнивает logit с age_vol на строгом участке. Вклад калибровки равен разности взвешенных квадратов разрыва между средним прогнозом и частотой выхода в каждой пятой доле шкалы вероятности. Из него вычитается разность разрешения групп, то есть разброса их частот относительно общей. Общая неопределенность одинакова. Остаток внутри интервалов доводит сумму до исходной разности Брайера. Качество различения парами проверяется отдельно через AUC. [Калибровка](calibration.csv), [компоненты Брайера](brier_decomposition.csv)

{component_reading(summary['decomposition'])}

## Предел вывода

{conclusion}. Отдельная добавка стажа измеряется сравнением age_vol с vol_only. Разница полного logit с age_vol относится совместно к рангу ATR и взаимодействию стажа с рангом волатильности. Доля правильных пар внутри корзины и ошибка вероятности сами по себе не измеряют будущие продажи в USD. Пригодность нового правила для счета, цены исполнения и независимое окно остаются UNKNOWN. Новые заявки и портфельный прогон STOP{stop}
"""
