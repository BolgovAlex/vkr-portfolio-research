"""Раздел главы, собранный из повторяемых результатов"""

from fractions import Fraction


def number(value, places=6):
    return format(Fraction(value), f".{places}f").replace(".", ",")


def count_signs(group, scenario):
    counts = group["signs"][scenario]
    return " / ".join(str(counts[key]) for key in ("POSITIVE", "ZERO", "NEGATIVE", "UNKNOWN"))


def section(summary, thresholds, grid):
    economics = summary["economics"]
    actual = economics["all"]
    cta = economics["cta_pair"]
    technical = summary["technical"]
    example = next(row for row in thresholds if row["symbol"] == "NEE" and row["date"] == "2019-05-31")
    rate_effect = 100 * (Fraction(example["model_rate_usd"]) - Fraction(example["r87_secondary_rate_usd"]))
    scenario_labels = {
        "BP_000": "0 б.п.",
        "BP_001": "1 б.п.",
        "BP_010": "10 б.п.",
        "BP_100": "100 б.п.",
        "CENT_1": "1 цент на акцию",
    }
    table = "\n".join(
        f"| {label} | {count_signs(actual, scenario)} | {count_signs(cta, scenario)} |"
        for scenario, label in scenario_labels.items()
    )
    at_zero = {(row["date"], row["security_id"]): row["sign"] for row in grid if row["scenario"] == "BP_000"}
    at_ten = {(row["date"], row["security_id"]): row["sign"] for row in grid if row["scenario"] == "BP_010"}
    flips = ", ".join(
        f"{row['symbol']} {row['date']}" for row in thresholds
        if at_zero[(row["date"], row["security_id"])] == "POSITIVE"
        and at_ten[(row["date"], row["security_id"])] == "NEGATIVE"
    )
    missing = ", ".join(f"{row['symbol']} {row['date']}" for row in thresholds if row["status"] == "UNKNOWN")
    initial = actual["signs"]["BP_000"]
    layouts = technical["layouts"]

    return f"""# Какое снижение цены продажи поглощает выгоду от права

Сравниваем прежнюю стоимость 100 акций по PREV и условную продажу на дату права в отдельных примерах США 2019 и 2021 годов. Право на выплату уже принадлежит продавцу и учитывается один раз по условному номиналу. Комиссия составляет 3 б.п. от выручки продажи. Издержки исходной покупки в расчете отсутствуют

## Граница

Если $p_0$ и $p$ - прежняя оценка PREV и кандидат S04 в центах за акцию, $r$ - номинал в USD за акцию, $s$ - доля снижения цены продажи, то изменение на 100 акций в USD равно

$$G(s) = p(1-s)(1-0.0003)-p_0+100r$$

Один цент цены на 100 акций соответствует одному USD до комиссии. Наклон $G$ равен $-0.9997p$, поэтому при $G(0)\\geq 0$ граница равна $s^*=G(0)/(0.9997p)$. В процентах цены это $100s^*$, в б.п. - $10000s^*$. Равенство допустимо. Последний допустимый целый сдвиг в центах равен $\\lfloor ps^*\\rfloor$, а первый нарушающий на один цент больше, если цена остается положительной. Если корень достигает единицы или лежит выше нее, результат неотрицателен при любой положительной цене продажи. При $G(0)<0$ продажа уже дает убыток при нулевом сдвиге. Без известной ставки $r$ знак и граница имеют статус UNKNOWN

## Численный результат

Исходный результат положителен у {initial['POSITIVE']} из {actual['cases']} случаев, отрицателен у {initial['NEGATIVE']}, равенство наблюдается у {initial['ZERO']}, ставка отсутствует у {initial['UNKNOWN']}. Среди положительных пороги составляют от {number(actual['threshold_bp_min'])} до {number(actual['threshold_bp_max'])} б.п. от кандидата S04. У {cta['cases']} из {actual['cases']} случаев есть пара CTA, во всех {economics['cta_exact_price_matches']} случаях цена пары совпадает с кандидатом. У положительных случаев с парой CTA пороги лежат между {number(cta['threshold_bp_min'])} и {number(cta['threshold_bp_max'])} б.п. [Границы по выпускам](thresholds.csv)

| Снижение цены продажи | Все {actual['cases']} случаев | {cta['cases']} случаев с парой CTA |
| --- | ---: | ---: |
{table}

В каждой ячейке указаны положительные / равные нулю / отрицательные / UNKNOWN. Сдвиги в б.п. применены к цене без округления. На сетке 10 б.п. знак впервые меняется у {flips}. Один цент равен от {number(economics['one_cent_bp_min'])} до {number(economics['one_cent_bp_max'])} б.п. в зависимости от цены. В этом наборе он уменьшает результат условной продажи на 0,9997 USD и сохраняет исходные знаки всех {actual['cases'] - initial['UNKNOWN']} известных случаев [Сетка чувствительности](grid.csv)

**Пример NEE, {example['date']}**. Прежняя цена {number(Fraction(example['previous_cents']) / 100, 2)} USD, кандидат и пара CTA {number(Fraction(example['candidate_cents']) / 100, 2)} USD. При номинале {number(example['model_rate_usd'], 2)} USD на акцию изменение после комиссии без снижения составляет {number(example['change_after_fee_usd'], 4)} USD. Вторичная ставка R87 {number(example['r87_secondary_rate_usd'], 4)} USD дала бы {number(example['r87_secondary_change_after_fee_usd'], 4)} USD. Разница {number(rate_effect, 2)} USD целиком относится к ставке права при той же цене и комиссии. При номинале R88 граница составляет {number(example['threshold_pct'])}% или {number(example['threshold_bp'])} б.п. Сдвиг на {example['last_cent']} центов оставляет {number(example['change_at_last_cent_usd'], 4)} USD, сдвиг на {example['first_bad_cent']} центов дает {number(example['change_at_first_bad_cent_usd'], 4)} USD

## Техническая проверка

Проверка по дате и обязательным полям R87 пропустила {technical['r87_rule_ok']} из {technical['examples']} заголовков. Три структуры представлены {layouts['LEGACY']} заголовками Legacy, {layouts['PILLAR_WITH_TICK']} Pillar с полем tick и {layouts['PILLAR_WITHOUT_TICK']} Pillar без tick. Разбор использует имена колонок и проверяет точную ширину каждой переданной строки. На искусственных данных он различает пустой прежний день и перенос закрытия, проверяет суффикс и выбирает версию по времени, числовым частям последовательности и номеру строки [Заголовки](headers.csv), [Искусственные примеры](parser_checks.csv)

Совпадающих дат с квитанциями R87 {technical['date_overlap_with_r87']}. У {technical['prior_stop']} прежних файлов сохранен STOP. Квитанции содержат общий код HEADER_OR_SCHEMA. У {technical['prior_stop_matching_sizes']} стопов совпали ожидаемый и наблюдаемый размеры, исходных файлов в проекции нет. Конкретный сбой декодирования, даты, структуры CSV или обязательных полей для этих дат остается UNKNOWN без прежних исходных строк [Отказы R87](r87_refusals.csv)

## Область применимости

У {missing} право в USD неизвестно. Для MRK и T единицы суммы не подтверждены, для O на 30 апреля подходящей записи нет. Для остальных суммы и принадлежность права условны, часть соответствий опирается на исторический символ. Пара CTA дает независимое сравнение уровня цены в рамках сводки. Официальное закрытие, фактическое исполнение заявки и проскальзывание в стакане остаются UNKNOWN. Выручка в формуле относится к расчетам, фактическая доступность денег для новой покупки неизвестна. Допуск рыночной сделки сохраняет STOP
"""
