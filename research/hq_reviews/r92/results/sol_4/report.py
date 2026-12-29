"""Материал для главы о единицах измерения и первом отказе"""

from fractions import Fraction


def number(value, places=6):
    return "UNKNOWN" if value is None else format(Fraction(value), f".{places}f").replace(".", ",")


def section(result, probes, pairs, weights):
    counts = result["pair_relation_counts"]["ALL"]
    drift, border = counts["drift_relation"], counts["refusal_relation"]
    example = next(r for r in probes if r["year"] == "2019" and r["signal"] == "2018-12-31"
                   and r["security_id"] == "CUSIP.ZZ0000001" and r["side"] == "buy" and r["variant"] == "BASELINE")
    tie = next(r for r in pairs if r["drift_relation"] == "CENT_TIE_BROKEN")
    flip = next(r for r in pairs if r["refusal_relation"] == "STRICT_REVERSAL")
    fail = next(r for r in probes if r["blocks_next_decision"] is True)
    missing = next(r for r in probes if r["required_exit"] and r["year"] == fail["year"] and r["signal"] == fail["signal"]
                   and r["security_id"] == fail["security_id"] and r["variant"] == "MISSING_CLOSE")
    current = result["ranges"]
    marks = current["signal_mark_cents"]
    weighted_buy, weighted_sell, weighted_both = (next(r["weighted_adverse_close_bp_from_signal"] for r in weights
                                        if r["year"] == "ALL" and r["universe"] == "ACTIVE_BASELINE" and r["side"] == side)
                                   for side in ("buy", "sell", "any"))
    return f"""# Как центы и относительный сдвиг меняют порядок ценовых рисков

В двух учебных календарях США 2019 и 2021 годов проверяем {result['calendar_signals']} сигнала и ближайшее закрытие после каждого. Версия входов {result['base_sha']}. Сигнальные отметки известны до подачи, Close поступает на следующей сессии. По всем сигналам сверено {result['signal_marks_checked']} отметок с фиксированной формулой R92. На том же закрытии сверяем только пересечение кодов, получено {result['mark_intersection_checks']} совпадений [Проверка отметок](mark_checks.csv), [План](../../../PLAN.md)

## Две базы для б.п.

Пусть $M$ - отметка сигнала, $C$ - Close, $L$ - лимит в целых центах, $d=1$ для покупки и $d=-1$ для продажи. Неблагоприятное наблюдаемое отклонение равно $d(C-M)$ центов и $10000d(C-M)/M$ б.п. В пробах целый лимит берется внутри строгой полосы 500 б.п., $L=M+d\\lfloor M/20\\rfloor$. При касании исполняется вся заявка. Первое недопустимое значение на ценовой сетке равно $L+d$. От сигнала его расстояние делится на $M$, дополнительный шаг от исполнимого Close делится на $C$. У Close за пределами лимита дополнительный шаг равен нулю, потому что отказ уже наступил

Например, по {example['security_id']} на сигнале {example['signal']} отметка {example['signal_mark_cents']} центов, на закрытии {example['date']} цена {example['close_cents']} центов. У покупки изменение +{example['adverse_close_cents']} цент, или {number(example['adverse_close_bp_from_signal'])} б.п. от отметки. Предельная цена {example['limit_cents']} центов, первая цена отказа {example['first_reject_limit_price_cents']} центов. От сигнала это {example['first_reject_cents_from_signal']} центов и {number(example['first_reject_bp_from_signal'])} б.п., от Close - {example['additional_adverse_cents_from_close']} центов и {number(example['additional_adverse_bp_from_close'])} б.п. Комиссия за 100 исполненных акций по Close составляет {number(Fraction(example['fee_micro'], 1_000_000), 6)} USD

По исходному Close взвешенное отклонение {number(weighted_buy)} б.п. у покупок и {number(weighted_sell)} б.п. у продаж, вместе {number(weighted_both)} б.п. Вес равен абсолютному сигнальному номиналу заявки, размер каждой активной пробы 100 акций. Комиссия отдельно делится на исполненный номинал. Знаменатель доплаты за цену и знаменатель комиссии различаются [Взвешенные показатели](weighted.csv)

## Касание, отказ и пропуск

Выполнено {result['probes']} изолированных проб, из них {result['full_adapter_rows']} с обычной проверкой R83. В {result['opening_sale_limit_only']} пробах начальной продажи расчет лимита дан при отдельно заданных 100 акциях. R83 возвращает STOP, поскольку первый сигнал требует пустой счет. Результат проверки самого лимита хранится вместе с отказом адаптера [Строки проб](probes.csv)

Отдельно проверены {result['mandatory_exit_cases']} обязательных выхода. На первом недопустимом центе все {result['mandatory_exit_blockers']} выхода оставляют акции. Блокировка относится к {result['mandatory_exit_inside_calendar']} следующим сигналам внутри календарей, в {result['mandatory_exit_outside_calendar']} случаях следующий сигнал вне горизонта. При удаленной цене все {result['mandatory_exit_missing']} вызова дают UNKNOWN, сведения о результате лимитной проверки отсутствуют [Отказы и пропуски](refusals.csv)

На {fail['date']} у {fail['security_id']} обязательный выход из {fail['held']} акций допускается начиная с {fail['limit_cents']} центов. При цене {fail['close_cents']} центов исполнено {fail['filled']} акций, комиссия {fail['fee_micro']} микро-USD, остаток {fail['remaining_shares']}. Следующий сигнал {fail['next_blocked_signal']} блокируется. Если убрать цену того же выпуска, R83 возвращает {missing['adapter_status']} с причиной {missing['issue_reason']}

## Как меняется порядок

Сравниваем каждую неупорядоченную пару из 16 активных выпусков на одном сигнале и одном следующем закрытии. Ключи выпуска внутри пары возрастают. Используем исходный Close и знак покупки, зеркальное сравнение для продаж повторило бы классификацию. Смены состава и обязательные выходы остаются в таблице проб. Итого {result['pairs']} пар [Все сравнения](pairs.csv)

| Мера от сигнала | Равенство в центах, разные б.п. | Строгая перестановка |
| --- | ---: | ---: |
| Отклонение Close | {drift.get('CENT_TIE_BROKEN', 0)} | {drift.get('STRICT_REVERSAL', 0)} |
| Шаг до первого отказа | {border.get('CENT_TIE_BROKEN', 0)} | {border.get('STRICT_REVERSAL', 0)} |

У двух положительных сдвигов $a<b$ центов порядок меняется, если отношение цен сигнала для большего и меньшего сдвига превышает $b/a$. Для отрицательных сдвигов действует то же сравнение по модулям. Здесь модуль ненулевого наблюдаемого изменения равен 1 или 2 центам. Максимальное отношение сигнальных цен {number(Fraction(marks['maximum'])/Fraction(marks['minimum']))} меньше 2, поэтому строгих перестановок у Close нет. На {tie['date']} у {tie['left']} и {tie['right']} одинаковый сдвиг {tie['left_drift_cents']} цент при отметках {tie['left_mark_cents']} и {tie['right_mark_cents']} центов дает {number(tie['left_drift_bp'])} и {number(tie['right_drift_bp'])} б.п.

У порогов такой гарантии нет. На {flip['date']} для {flip['left']} граница находится на расстоянии {flip['left_refusal_cents']} центов, для {flip['right']} - {flip['right_refusal_cents']} центов. После деления на цены сигнала порядок обратный, {number(flip['left_refusal_bp'])} против {number(flip['right_refusal_bp'])} б.п. Округление предельной допустимой цены сдвигает ее от 500 б.п. на величину от {number(current['rounding_vs_500_bp']['minimum'])} до {number(current['rounding_vs_500_bp']['maximum'])} б.п. Первый отказ наступает от {number(current['first_reject_bp_from_signal']['minimum'])} до {number(current['first_reject_bp_from_signal']['maximum'])} б.п. от сигнала

## Область применения

Проверки относятся к отдельным искусственным состояниям, собранным по одной формуле цены. Изолированные OK, UNKNOWN и STOP сохраняют подтвержденный префикс R84 и новые относительные показатели. Фактическое рыночное исполнение и величина проскальзывания остаются UNKNOWN [Проверки префикса](prefix_analysis.json)
"""
