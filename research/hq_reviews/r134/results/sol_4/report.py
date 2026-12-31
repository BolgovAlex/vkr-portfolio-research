"""Раздел ВКР из агрегатов R134"""

from r134.results.sol_4.study import MODELS


def decimal(value, digits=6):
    return "UNKNOWN" if value is None else f"{value:.{digits}f}".replace(".", ",")


def table(headers, rows):
    def row(values):
        return "| " + " | ".join(map(str, values)) + " |"

    return "\n".join((row(headers), row(["---"] * len(headers)), *(row(values) for values in rows)))


def delta_text(item):
    if item["logit_minus_tenure"] is not None:
        return decimal(item["logit_minus_tenure"])
    if item["delta_lower"] is not None:
        return f"[{decimal(item['delta_lower'], 3)}; {decimal(item['delta_upper'], 3)})"
    return "UNKNOWN"


def score_table(rows):
    sample = {"all": "Все следующие сигналы", "next_ready": "Следующая корзина допущена"}
    period = {"strict": "До 28.06.2019", "full": "Все окно"}

    def metric(item, model):
        return "скрыто" if item["status"] == "ROUNDED_INTERVAL" else decimal(item[model])

    return table(
        ("Конец перехода", "Пары", "Месяцы", "Строки", "Общая частота", "Стаж", "Логистика", "Логистика минус стаж"),
        ([period[item["period"]], sample[item["sample"]], item["days"], item["rows"],
          *(metric(item, model) for model in MODELS), delta_text(item)] for item in rows),
    )


def calibration_example(rows):
    observed = [item for item in rows if item["period"] == "full" and item["status"] == "OK"]
    if not observed:
        return "Публикуемые средние в интервалах калибровки имеют статус UNKNOWN. [Калибровка](calibration.csv)"
    low = [item for item in observed if item["bin"] == 1]
    pool = low or observed
    names = {"rate": "Общая частота", "tenure": "Стаж", "logit": "Логистика"}
    return table(
        ("Контроль или модель", "Интервал", "Месяцы", "Строки", "Средний прогноз", "Частота", "Частота минус прогноз"),
        ([names[item["model"]], f"{decimal(item['lower'], 1)}-{decimal(item['upper'], 1)}",
          item["days"], item["rows"], decimal(item["mean_predicted"], 4),
          decimal(item["observed_rate"], 4), decimal(item["observed_minus_predicted"], 4)]
         for item in pool),
    )


def conclusions(scores):
    by_key = {(item["period"], item["sample"]): item for item in scores}
    primary = by_key["strict", "all"]
    strict = primary["logit_minus_tenure"]
    full = by_key["full", "all"]["logit_minus_tenure"]
    diagnostic = by_key["strict", "next_ready"]
    diag_delta = diagnostic["logit_minus_tenure"]
    diag_low = diagnostic["delta_lower"]
    diag_high = diagnostic["delta_upper"]
    if strict is None:
        return (
            "Основная парная оценка имеет статус UNKNOWN",
            "Для следующего опыта оставить контроль по стажу и сначала восстановить знаменатель оценки",
        )
    direction = "снижение" if strict < 0 else "повышение" if strict > 0 else "совпадение"
    full_note = "Совпадение знака на всем окне имеет статус UNKNOWN"
    if full is not None:
        agrees = (strict < 0) == (full < 0) and (strict > 0) == (full > 0)
        full_note = f"На всем окне знак {'сохраняется' if agrees else 'меняется'}"
    diag_note = "По редкому дополнению вывод о знаке диагностического эффекта остается UNKNOWN"
    if (diag_delta is not None and diag_delta < 0) or (diag_high is not None and diag_high <= 0):
        diag_note = "Среди переходов между допущенными корзинами логистика также дает меньшую ошибку"
    elif (diag_delta is not None and diag_delta >= 0) or (diag_low is not None and diag_low >= 0):
        diag_note = "Среди переходов между допущенными корзинами снижения ошибки у логистики нет"
    relative = ""
    if primary["tenure"] > 0 and strict:
        relative = f", или {decimal(100 * abs(strict) / primary['tenure'], 2)}% ошибки контроля"
    finding = f"На строгом участке {direction} ошибки соответствует разности {decimal(strict)}{relative}. {full_note}. {diag_note}"
    if strict < 0:
        next_step = (
            "Сохранить формулу и контроль по стажу для парной проверки на независимом времени. "
            "Пользу для сделок проверять отдельным правилом с затратами и прежними лимитами после допуска нового опыта"
        )
    else:
        next_step = (
            "Для следующей проверки устойчивости состава оставить контроль по стажу. "
            "Оценку возможной экономии проводить отдельно на фиксированном правиле с тем же общим весом и лимитами"
        )
    return finding, next_step


def section(summary):
    scope, coverage, profile = summary["scope"], summary["coverage"], summary["profile_counts"]
    statuses = summary["forecast_status_counts"]
    outcome_labels = {"next_ready": "Следующая корзина допущена", "next_refused": "Общий отказ"}
    periods = {"strict": "До 28.06.2019", "full": "Все окно"}
    double = table(
        ("Конец перехода", "Следующая корзина", "Месяцы", "Строки", "Без связи"),
        ([periods[item["period"]], outcome_labels[item["next_group"]], item["days"], item["rows"], item["exits"]]
         for item in summary["outcomes"]),
    )
    purchases = table(
        ("Книга", "Следующий сигнал", "Известные даты", "Даты с покупками", "Объем покупок без связи, %"),
        ([item["book"], "Любой" if item["sample"] == "all" else "Только допущенный",
          item["days"], item["days_with_purchases"], decimal(item["share_no_next_link_pct"], 2)]
         for item in summary["purchase_exposure"]),
    )
    finding, next_step = conclusions(summary["comparisons"])
    stop_note = ""
    if summary["status"] == "STOP":
        stop_note = "\n\nИтоговый статус STOP. Причины и покрытие частичного результата приведены в [summary.json](summary.json)"
    privacy_note = ""
    if any(item["status"] == "ROUNDED_INTERVAL" for item in summary["comparisons"]):
        privacy_note = (
            "\n\nИнтервал в таблице показывает точность публикации разности. Для выборок, "
            "отличающихся менее чем на пять дат, отдельные ошибки скрыты, разность лежит в "
            "показанном интервале шириной 0,001. Этот интервал не оценивает статистическую неопределенность"
        )
    return f"""# Можно ли заранее увидеть потерю прямой связи

В истории разработки США {scope['ready']} допущенных сигналов из {scope['signals']}. До 28.06.2019 по дате окончания перехода допущено {scope['strict_ready']} из {scope['strict_signals']}. Парная проверка Брайера охватывает {scope['evaluated']} строгих и {coverage['full_evaluated']} всех доступных месяцев с прогнозом всех трех вариантов, включая общий отказ на следующем сигнале. Последняя доступная дата дает {coverage['right_censored_rows']} строк с цензурированным исходом. Состояние этого исхода UNKNOWN

На сигнале прогнозируется вероятность того, что у выпуска не окажется прямой связи со следующей корзиной. Отсутствие связи может следовать из изменения выбранных бумаг, неустановленного соответствия или отказа всей следующей корзины. Модельный выход не устанавливает делистинг. Стаж измерен числом последовательных сигналов с прямой связью в текущем составе. Его группы 1, 2-3 и 4+ образуют основной простой контроль. Второй контроль использует общую прошлую частоту. Логистика использует непрерывный логарифм стажа, относительные ранги волатильности и ATR, а также взаимодействие стажа с рангом волатильности

## Парная ошибка прогноза

{score_table(summary['comparisons'])}

Брайер усредняет квадрат ошибки по меткам каждого сигнала, затем по месяцам с равным весом. Отрицательная разность соответствует меньшей ошибке логистики. Начальный прогрев использует 24 даты, чей переход завершился строго раньше сигнала. В {statuses['WARMUP']} допущенных сигналах прогноз еще отсутствует. Фиксированная модель обучалась {profile['fit_attempts']} раз, включая прогноз последнего сигнала при допуске. При единственном классе доступны только контроли, таких прогнозных дат {statuses['ONE_CLASS']}

{finding}. Диагностика использует готовые прогнозы на переходах к следующей допущенной корзине. Факт следующего допуска не влияет на признаки, обучение и выдачу. Подмена будущего состава в синтетической проверке изменила ответы при тех же ранее выданных прогнозах{privacy_note}

## Калибровка

Внутри пятой доли шкалы вероятности исходный вес метки равен единице, деленной на число меток ее месяца. Средняя вероятность и наблюдаемая частота используют одну сумму этих весов. Ниже показан интервал низких вероятностей по всему доступному окну, остальные границы и строгий участок даны в таблице. Малые группы скрыты. [Калибровка по всем интервалам](calibration.csv)

{calibration_example(summary['calibration'])}

## Где исчезает связь и сколько покупок она затрагивает

{double}

Здесь учтены все допущенные сигналы с известной следующей корзиной, включая прогрев. При общем отказе все строки предыдущей корзины дают единицу. В остальных переходах выходом считается отсутствие прямой связи у конкретной метки

{purchases}

Для каждой книги числитель суммирует NAV × max(x − c, 0) по меткам без связи, знаменатель суммирует покупки всех текущих меток на тех же переходах. В выборке с допуском следующей корзины даты общего отказа исключены из обеих сумм. Доли измеряют назначенные покупки в USD на сохраненных решениях. Эта арифметика не устанавливает стоимость выхода, отложенные выплаты или реальное исполнение

## Вывод для следующей проверки

{next_step}. Оценка относится к модели целиком на данных разработки. Отдельный вклад рангов при той же непрерывной форме стажа, экономия оборота и результат на независимом окне остаются UNKNOWN. Новые портфельные решения и торговый расчет STOP{stop_note}
"""
