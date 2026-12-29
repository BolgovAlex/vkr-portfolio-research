"""Выходы статического разбора двух учебных календарей"""

from decimal import Decimal

from r97_sol1_evidence import MODELS, YEARS


def usd(micro: int) -> str:
    return format(Decimal(micro) / 1_000_000, ",.6f").replace(",", " ").replace(".", ",")


def ranges(rows: list[dict]) -> list[dict]:
    result = []
    for year in YEARS:
        for model in (*MODELS, "ALL"):
            group = [r for r in rows if r["year"] == year and (model == "ALL" or r["model"] == model) and r["buy_orders"]]
            if not group:
                continue
            c_low, c_high = min(group, key=lambda x: x["slack_c_micro"]), max(group, key=lambda x: x["slack_c_micro"])
            p_low = min(group, key=lambda x: x["shifted_slack_with_limit_micro"])
            p_high = max(group, key=lambda x: x["shifted_slack_with_limit_micro"])
            result.append(dict(
                year=year, model=model, buy_packets=len(group), buy_orders=sum(row["buy_orders"] for row in group),
                min_signal_cash_margin_micro=min(r["cash_after_reserve_micro"] for r in group),
                c_min_slack_micro=c_low["slack_c_micro"], c_min_slack_date=c_low["date"], c_min_slack_model=c_low["model"],
                c_max_slack_micro=c_high["slack_c_micro"], c_max_slack_date=c_high["date"], c_max_slack_model=c_high["model"],
                p_min_slack_micro=p_low["shifted_slack_with_limit_micro"], p_min_slack_date=p_low["date"], p_min_slack_model=p_low["model"],
                p_max_slack_micro=p_high["shifted_slack_with_limit_micro"], p_max_slack_date=p_high["date"], p_max_slack_model=p_high["model"],
                shifted_refused_orders=sum(r["shifted_limit_refusals"] for r in group),
            ))
    return result


def chapter(packets, extremes, rejections, face, short, result) -> str:
    heading = "## Как лимит покупки защищает кассу\n"
    case = next((r for r in packets if r["year"] == "2019" and r["model"] == "M" and r["signal"] == "2019-01-31"), None)
    refused = next((r for r in rejections if r["year"] == "2019"), None)
    by_year = {item["year"]: item for item in short if item["status"] == "OK"}
    examples = {year: next((row for row in face if row["year"] == year and row["security_id"] == "CUSIP.ZZ0000004"), None)
                for year in YEARS}
    if result["status"] != "OK" or not all((case, refused, *examples.values())) or len(by_year) != 2:
        return heading + ("\nУчебный контроль имеет пропуск или противоречие. Подтвержденные пакеты, отрицательные статусы "
                          "и причины сохранены в [расчетах](packets.csv) и [сводке](summary.json)\n")
    all_year = [row for row in extremes if row["model"] == "ALL"]
    table = "\n".join(f'| {row["year"]} | {row["model"]} | {row["buy_packets"]} | '
                      f'{usd(row["c_min_slack_micro"])} - {usd(row["c_max_slack_micro"])} | '
                      f'{usd(row["p_min_slack_micro"])} - {usd(row["p_max_slack_micro"])} |'
                      for row in extremes)
    later = "\n".join(
        f'| {row["year"]} | {row["signal"]} | {usd(row["first_whole_micro_to_lower_lot"] - 1)} | '
        f'{row["base_target_shares"]} | {row["conditional_target_shares"]} | {row["conditional_submitted_shares"]} |'
        for row in examples.values()
    )
    a, b = examples["2019"], examples["2021"]
    short_case = by_year["2019"]
    return heading + rf"""
При какой цене неиспользованный резерв покупки еще защищает кассу и когда изменение кассы начинает менять следующие заявки? Для H, B и M использованы сохраненные учебные пакеты на календарях США 2019 и 2021 годов. Базовые заявки и их лимиты зафиксированы

Пусть $q_i$ - поданное количество покупки, $L_i$ - лимит в центах, $r_i$ - исполненное количество, а $P_i$ - модельная цена сделки. В микро-USD при комиссии 3 б.п. резерв на сигнале равен $R=10\,003\sum_i q_i L_i$. Он покрывается свободной кассой на сигнале. Сумма $V=10\,003\sum_i r_i P_i$ оплачивается на закрытии. При принятой покупке $P_i\le L_i$, при отказе $r_i=0$. Поэтому $0\le R-V\le R$. Неиспользованная часть раскладывается на резерв отказанных количеств и запас цены исполненных покупок

$$
R-V=10\,003\sum_i(q_i-r_i)L_i+10\,003\sum_i r_i(L_i-P_i)
$$

На сигнале {case["signal"]} у M в исходной кассе {usd(case["cash_on_signal_micro"])} USD, лимитный резерв покупок {usd(case["reserve_micro"])} USD. Свободный остаток после резерва {usd(case["cash_after_reserve_micro"])} USD. Номинал продажи {usd(case["sale_gross_c_micro"])} USD и выплата {usd(case["paid_on_execution_day_micro"])} USD относятся к следующей сессии. Резерв опирается только на доступную кассу сигнала. Оплата по отметке $C$ составила {usd(case["buy_paid_c_micro"])} USD. При сдвиге к $P=C+\lceil C/1000\rceil$ та же подача требует {usd(case["shifted_payment_with_limit_micro"])} USD и оставляет {usd(case["shifted_slack_with_limit_micro"])} USD неиспользованного резерва

| Год | Книга | Пакеты с покупкой | Неиспользованный резерв по C, USD | По P на тех же заявках, USD |
| --- | --- | ---: | ---: | ---: |
{table}

Всего проверено {sum(row["buy_packets"] for row in all_year)} пакета с покупками. Все сохраненные покупки при сдвиге к $P$ укладываются в лимиты. Порог отказа проверен отдельно на том же пакете. При лимите {refused["limit_cents"]} центов для ZZ0000004 последнее допустимое закрытие равно {refused["last_allowed_close_cents"]} центов, цена сделки {refused["last_allowed_p_cents"]}. Следующее закрытие {refused["first_refused_close_cents"]} дает {refused["first_refused_p_cents"]} и отказ. В самом деле, $C+\lceil C/1000\rceil\le L$ равносильно $1001C\le1000L$. При отказе освобождаются {usd(refused["extra_released_by_refusal_micro"])} USD резерва этой заявки. Если условно оплатить все ее количество за лимитом, оно потребует на {usd(refused["hypothetical_overpayment_micro"])} USD больше выделенного резерва

### Когда меняется лот M

Желаемая заявка равна целевому лоту минус входящий остаток. Кассовая отсечка уменьшает только покупку. Разность подач равна разности целей минус разность остатков и минус изменение объема кассовой отсечки. Разность исполнений дополнительно учитывает изменение объема отказов. Структурный вход или выход выпуска выделяется отдельно: в таком ключе отсутствующая цель не подменяется нулем

В отдельной пробе первой сессии M остаются те же {short_case["shares"]} акций. Цена покупки повышается с {short_case["close_cents"]} до {short_case["price_cents"]} центов. Прямой ценовой расход равен {usd(short_case["slip_micro"])} USD, добавочная комиссия {usd(short_case["extra_fee_micro"])} USD. Касса и NAV уменьшаются на {usd(short_case["loss_micro"])} USD. В одношаговом сравнении изменение цели, подачи и исполненного количества равно нулю

На втором сигнале рассматриваем отдельно прежнюю доказанную грань M и переносим только эти {usd(short_case["loss_micro"])} USD в ее денежную базу. Входящие количества и отметки этой статической пробы фиксированы. Если $z$ - непрерывная денежная цель бумаги на потолке, $E_i$ - стоимость ее входящего остатка, а $E_0$ - стоимость остальных остатков, то

$$
N=10z+f\left(E_0+\sum_i |z-E_i|\right),\qquad f=0{{,}}0003
$$

При прежних знаках изменений уменьшение $N$ на $D$ дает снижение $z$ на $D/(10+f\sum_i\operatorname{{sgn}}(z-E_i))$. Для первого уменьшения целого лота нужно пересечь нижнюю границу $z=q_i\,\mathrm{{цена}}_i$. При точном касании целое количество сохраняется. Знаки и граница проверены в представлении once/exact для зафиксированной грани

| Календарь | Второй сигнал | Потеря NAV до касания первого целого, USD | Прежняя цель ZZ0000004 | Условная цель | Условная подача |
| --- | --- | ---: | ---: | ---: | ---: |
{later}

В 2019 потеря {usd(a["first_direct_cost_micro"])} USD уже пересекает границу {usd(a["first_whole_micro_to_lower_lot"]-1)} USD, и покупка ZZ0000004 сокращается с {a["base_submitted_shares"]} до {a["conditional_submitted_shares"]} акций при прежнем входящем остатке. В 2021 запас до границы {usd(b["first_whole_micro_to_lower_lot"]-1)} USD больше той же потери, поэтому целые покупки сохраняются. Оба расчета относятся к замороженным состояниям второго сигнала, и касса покрывает их покупки. Они показывают два механизма переноса начального расхода, а адаптивные результаты шести счетов остаются UNKNOWN до общей сборки. Рыночное исполнение и глубина стакана здесь вне наблюдений

[Пакеты и денежные статьи](packets.csv), [крайние значения](extrema.csv), [проба отказа](refusal_probes.csv), [границы лота M](m_face.csv)
"""
