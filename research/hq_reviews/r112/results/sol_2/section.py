"""Фрагмент главы о различии совместной и независимой частот."""

from fractions import Fraction


def count(value):
    return f"{value:,}".replace(",", " ")


def pct(value):
    return f"{100 * value:.2f}".replace(".", ",")


def _ratio(n, d):
    return f"{count(n)} / {count(d)} ({pct(n / d)}%)"


def _rows(groups):
    for group, row in groups.items():
        total = row["checked_pairs"]
        yield (f"| {group} | {count(total)} | {row['equal']} | {_ratio(row['sync_higher'], total)} | "
               f"{_ratio(row['sync_lower'], total)} | {count(row['known_pairs'])} |")


def _maxima(groups, denominator):
    for group, row in groups.items():
        item = row["first_maximum"]
        magnitude = Fraction(row["max_abs_numerator"], denominator)
        yield (f"| {group} | {magnitude}, {pct(float(magnitude))} п.п. | {row['maximum_dates']} | "
               f"{row['maximum_pairs']} | {item['signal']}, t={item['t']}, ({item['i']}, {item['j']}) | "
               f"{item['key_i']}, {item['key_j']} | ({item['bit_i']}, {item['bit_j']}), пара {item['pair']} |")


def render(summary):
    groups = summary["groups"]
    first = groups["FIRST"]
    last = groups["LAST"]
    denom = summary["probability_denominator"]
    view = summary["example"]["forecast"]
    future = summary["example"]["evaluation"]
    total_keys = summary["inputs"]["unique_keys"]
    known_keys = summary["inputs"]["outcome_states"]["KNOWN"]
    return "\n".join((
        "# Когда общие месяцы меняют оценку совместного неблагоприятного изменения",
        "",
        "На каждом сигнале для каждого выпуска берем шестое наименьшее изменение скорректированной цены "
        "из 60 ранее доступных месяцев от t-61 до t-2. Событие пары означает, что следующее изменение каждого выпуска "
        "не превышает его собственного порога. SYNC сохраняет общие месяцы и делит число совместных "
        "попаданий на 60. IND перемножает две индивидуальные частоты. Модуль разброса оценивается "
        "отдельно средним абсолютным различием двух изменений. В IND для этого берутся 3 600 сочетаний",
        "",
        f"В каждом срезе знаменатель сравнения прогнозов равен 175 × 120 = {count(first['checked_pairs'])} "
        "пар, 120 неупорядоченных пар на сигнал. На каждом из "
        f"{count(sum(first['threshold_hit_counts'].values()))} мест FIRST и "
        f"{count(sum(last['threshold_hit_counts'].values()))} мест LAST порог включает ровно 6 из 60 прошлых наблюдений. "
        f"Поэтому IND равен 36/{denom}, или 1%, а SYNC принимает кратные 60/{denom} значения. "
        "Нулевое число совпадений следует из этой дискретности частот",
        "",
        "| Срез | Пар прогнозов | SYNC = IND | SYNC выше IND | SYNC ниже IND | Пар с двумя известными исходами |",
        "|---|---:|---:|---:|---:|---:|",
        *_rows(groups),
        "",
        "### Пары с наибольшим расхождением",
        "",
        "| Срез | Максимум абсолютного разрыва | Дат с максимумом | Пар с максимумом | Первый сигнал и столбцы | Ключи | Поздние индикаторы |",
        "|---|---:|---:|---:|---|---|---|",
        *_maxima(groups, denom),
        "",
        "У этих двух пар в прошлом пять совместных попаданий из 60, поэтому SYNC дает 8,33%, "
        "а IND дает 1%. Сигнал и пара для примера выбраны по прогнозному разрыву, при равенстве "
        "в порядке даты и столбцов. Исход присоединен после выбора. Среди пар с максимальным разрывом "
        f"доля следующих совместных попаданий составила {_ratio(first['maximum_joint_events'], first['maximum_pairs_known'])} "
        f"в FIRST и {_ratio(last['maximum_joint_events'], last['maximum_pairs_known'])} в LAST. "
        "Это описание крайних разрывов внутри данной выборки. Надежность вероятностей "
        "по одним крайним случаям остается неизвестной",
        "",
        "### Что показывает просмотр на одном сигнале",
        "",
        f"На сигнале {view['signal']} у пары FIRST ({view['i']}, {view['j']}) с ключами {view['key_i']} и "
        f"{view['key_j']} пороги равны {pct(view['threshold_i'])}% и {pct(view['threshold_j'])}%. "
        f"На дату сигнала видны SYNC {pct(view['prob']['SYNC'])}% (2 из 60) и IND {pct(view['prob']['IND'])}% "
        f"(36 из {denom}). Прогноз среднего модуля разности равен {pct(view['spread']['SYNC'])} п.п. "
        f"в SYNC и {pct(view['spread']['IND'])} п.п. в IND. Режим просмотра получает эти числа из трех "
        "предварительно закрепленных таблиц",
        "",
        f"Ретроспективная проверка добавляет изменения {pct(future['value_i'])}% и {pct(future['value_j'])}%. "
        f"Оба выше своих порогов, совместное событие равно {future['pair']}, абсолютная разность "
        f"{pct(future['absolute'])} п.п. По всем сигналам известны {count(known_keys)} из {count(total_keys)} "
        f"уникальных исходов по парам (сигнал, выпуск). У {total_keys - known_keys} ключей исход неизвестен. "
        "При пропуске совместный индикатор и модуль остаются пустыми. Известное значение второй бумаги сохраняется",
        "",
        "Таблицы описывают архивную выборку разработки США. Окна и пары пересекаются. Даты доступности "
        "условны и не подтверждают историю публикаций у поставщика. Исполнение, прибыль и годовой "
        "рыночный риск остаются UNKNOWN, допуск к торговому расчету STOP",
        "",
        "[Прогноз и оценка первой пары](examples.csv) | [Все сигналы и наибольшие разрывы](differences.csv) | "
        "[Все пары с максимумом группы](maxima.csv) | [Машинный пример до исхода](forecast_425_first.json) | "
        "[Машинный пример с исходом](evaluate_425_first.json)",
        "",
    ))
