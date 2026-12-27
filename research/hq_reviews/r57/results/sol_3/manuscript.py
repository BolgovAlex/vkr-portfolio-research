"""Фрагмент главы и ответы для защиты на рассчитанных значениях."""

from figure import decimal_text, signed_usd, usd, write_figure


def get_row(rows, **keys):
    return next(row for row in rows if all(row[k] == value for k, value in keys.items()))


def write_manuscript(output, results):
    fee = 10
    months = [get_row(results["monthly_pairs"], fee_bp=fee, pair="B-M", period=p) for p in ("JAN", "FEB", "FULL")]
    jan, feb, full = months
    income = {model: get_row(results["income"], fee_bp=fee, model=model, period="FULL") for model in ("B", "M")}
    reversals = [row for row in results["daily_pairs"] if row["fee_bp"] == fee and row["pair"] == "B-M"
                 and row["mark_gap_micro"] * row["payment_proxy_gap_micro"] < 0]
    peak = get_row(results["max_distortion"], fee_bp=fee, pair="B-M", period="FULL", peak_measure="payment_proxy_effect_bp")
    reversal = get_row(results["omission_witnesses"], fee_bp=fee, pair="B-M", criterion="MIN_OMISSIONS_REVERSAL")
    nearest = get_row(results["omission_witnesses"], fee_bp=fee, pair="H-M", criterion="NEAREST_EQUALITY_WITH_PAIR_EFFECT")
    rights_jan = abs(jan["ending_rights_gap_micro"])
    table_rows = []
    for title, row in zip(("Январь", "Февраль", "Весь срок"), months, strict=True):
        values = [signed_usd(row[k]) for k in ("mark_gap_micro", "payment_proxy_gap_micro", "payment_proxy_effect_micro")]
        table_rows.append(f"| {title} | {' | '.join(values)} |")
    table = "\n".join(table_rows)
    reversal_dates = ", ".join(str(int(row["end"][8:])) for row in reversals)
    section = f"""## Дивидендные права и сравнение стоимости

На двух решениях по американским акциям учет только выплат завышает преимущество Келли с бустингом над календарным Марковицем за весь срок на {usd(full['payment_proxy_effect_micro'])} USD и меняет порядок этих стратегий на четырех январских закрытиях. При полном учете прав Келли с бустингом завершает участок с преимуществом {usd(full['mark_gap_micro'])} USD. Сравнение охватывает период с 31 декабря 2019 года по 28 февраля 2020 года при тарифе 10 базисных пунктов за сторону и сохраненных количествах акций

Дивиденд увеличивает стоимость счета в день возникновения права. При условной выплате требование уменьшается, а касса растет на ту же сумму. За весь срок Келли с бустингом начислено {usd(income['B']['earned_micro'])} USD, из них {usd(income['B']['paid_micro'])} USD условно погашено и {usd(income['B']['open_micro'])} USD осталось в требованиях. У Марковица соответствующие суммы составили {usd(income['M']['earned_micro'])}, {usd(income['M']['paid_micro'])} и {usd(income['M']['open_micro'])} USD. В разложении денежного преимущества бустинга вклад разницы начислений составляет {signed_usd(income['B']['earned_micro'] - income['M']['earned_micro'])} USD

В платежной оценке из стоимости на каждом закрытии вычитаются открытые требования. Месячное сравнение использует прирост каждой книги между двумя границами с одинаковым правилом учета. Все числа в таблице выражены в USD и показывают разницу между Келли с бустингом и календарным Марковицем

| Период | С правами | Только выплаты | Сдвиг разрыва |
|---|---:|---:|---:|
{table}

![Четыре январских закрытия со сменой порядка и разница месячных оценок в USD](figure.svg)

*Рисунок. Изменение разрыва между Келли с бустингом и календарным Марковицем при учете только условных выплат, тариф 10 б.п.*

На январской границе право Verizon увеличивает оценку Марковица на {usd(rights_jan)} USD относительно Келли с бустингом. Достаточно пропустить одно это событие, чтобы сменился лидер {reversal_dates} января. Например, на закрытии 10 января разрыв меняется с {signed_usd(reversal['baseline_gap_micro'])} до {signed_usd(reversal['resulting_gap_micro'])} USD. Максимальное искажение логарифмического разрыва от старта наблюдается 9 января и составляет {decimal_text(peak['payment_proxy_effect_bp'], 2)} б.п. У Келли с историей и Марковица порядок сохраняется при любом пропуске открытых событий из наблюдаемого набора. Пропуск права Paychex 3 февраля приближает разрыв этой пары к равенству, оставляя его на уровне {signed_usd(nearest['resulting_gap_micro'])} USD

В феврале в условных выплатах есть права, перенесенные с января. Пересчет обеих границ снижает февральское преимущество бустинга на {usd(abs(feb['payment_proxy_effect_micro']))} USD. Вычет только на последней дате, сохраняя исходную январскую оценку, завысил бы ответ на {usd(feb['final_only_minus_proper_micro'])} USD относительно правильной платежной оценки

Итоговый порядок на участке разработки сохраняется в обеих оценках, тогда как вывод о промежуточном превосходстве зависит от момента учета дивидендов. Поэтому для сравнения результатов нужно включать все возникшие права один раз и отдельно показывать выплаты. Фактическое зачисление и возможность повторной покупки за счет этих сумм остаются неизвестными
"""
    defense = f"""# Дивиденды и преимущество на двух решениях

**Тезис для выступления**

При тарифе 10 б.п. Келли с бустингом завершил двухмесячный участок с преимуществом {usd(full['mark_gap_micro'])} USD над календарным Марковицем. Учет только выплат увеличил бы его до {usd(full['payment_proxy_gap_micro'])} USD за счет исключения открытых требований. На четырех январских закрытиях такой учет также поменял бы лидера. На последнем закрытии порядок сохранился

**Почему при пересчете февраля меняются обе границы?**

На начало февраля у Марковица было на {usd(rights_jan)} USD больше открытых прав, к концу месяца разница составила {usd(abs(full['ending_rights_gap_micro']))} USD. В платежной оценке февральский разрыв снижается с {usd(feb['mark_gap_micro'])} до {usd(feb['payment_proxy_gap_micro'])} USD. Вычет только на конце завысил бы его на {usd(feb['final_only_minus_proper_micro'])} USD относительно пересчета обеих границ

**Как одно право меняет порядок и что известно о деньгах на счете?**

На закрытии 10 января у Марковица было право Verizon на {usd(rights_jan)} USD, у Келли с бустингом сумма по этому событию равнялась нулю. Пропуск одного общего ключа превращает отставание Келли с бустингом на {usd(abs(reversal['baseline_gap_micro']))} USD в преимущество на {usd(reversal['resulting_gap_micro'])} USD. В условном учете право погашено 3 февраля. День фактического брокерского зачисления и момент доступности денег для покупок остаются неизвестными
"""
    (output / "section.md").write_text(section, encoding="utf-8")
    (output / "defense.md").write_text(defense, encoding="utf-8")
    write_figure(output / "figure.svg", reversals, months)
