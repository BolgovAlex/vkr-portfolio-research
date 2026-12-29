"""Фрагмент рукописи по уже сохраненному учету TEST."""


def usd(value):
    whole, part = divmod(abs(value), 1_000_000)
    sign = "-" if value < 0 else ""
    grouped = f"{whole:,}".replace(",", " ")
    return f"{sign}{grouped},{part:06d}"


def integer(value):
    return f"{value:,}".replace(",", " ")


def render(summary, views):
    checks = summary["checks"]
    main = views["required_sale_failed"]
    plan, posted, following = main["plan"], main["result"], main["next"]
    issues = {row["key"]: row for row in posted["issues"]}
    offer = issues["T061"]
    terminal = views["terminal"]["result"]
    admitted = views["admitted"]
    empty = views["admitted_empty"]
    stopped = views["no_guarantee"]
    compared = summary["comparisons"]
    total = sum(row["compared_steps"] for row in compared)
    same_assets = sum(row["same_quantities"] for row in compared)
    cash_gap = sum(row["same_quantities_different_cash"] for row in compared)
    nonempty = sum(row["same_nonempty_quantities_different_cash"] for row in compared)
    same_cash = sum(row["same_cash"] for row in compared)
    same_opening = sum(row["same_opening"] for row in compared)
    cash_claims_gap = sum(row["same_cash_different_claims"] for row in compared)
    opening_claims_gap = sum(row["same_opening_different_claims"] for row in compared)
    terminal_equal = sum(row["terminal_same_quantities"] for row in compared)
    witness = next(row for row in summary["comparison_examples"] if row["case"] == "same_nonempty_quantities_different_cash")
    reserve_cnt = sum(row["conditional"] for row in plan["positions"] if row["conditional"] > 0)
    positive_claim_chains = sum(row["final_claims"] > 0 for row in summary["accounts"])
    terminal_cash = usd(terminal["cash"])
    return f"""### Раздельный учет заявки, кассы и требований

Проверены {integer(checks['steps'])} сохраненных переходов TEST по {checks['chains']} цепочкам и {integer(checks['links'])} переносов между соседними шагами. Для каждого перехода сверены исходные количества и отметки, все подписанные подачи и исполнения, списания, требования и оценки до сделки, сразу после нее и на закрытии. Статус STOP по ограничениям встречается на {integer(checks['gates']['NO_GUARANTEE'])} шагах. В этих случаях сохранены продажи и заблокированы покупки по заданному правилу. Технических остановок в проверенных журналах {checks['technical_stops']}. [Итоговые счета](accounts.csv)

Пусть $O$ - доступная касса на сигнале, $P$ - списание за покупки вместе с комиссией, $S$ - чистая выручка от продаж, $D$ - новые дивидендные права, $A_1$ - оценка конечных акций. Тогда касса закрытия $C=O-P$, требования $R=S+D$, а $V_1=C+R+A_1$. То же изменение стоимости получается по формуле $V_1-V_0=J-L-F+D$, где $J$ - переоценка конечных акций, $L$ - знаковый сдвиг цены исполнения от отметки и $F$ - комиссия. Следующий сигнал в NEXT начинает с $C+R$. До него требования учитываются в NAV отдельно от расходуемых денег

На шаге H/1/32 условный резерв на {integer(reserve_cnt)} акций составил {usd(plan['conditional_reserve'])} USD. Для продажи {offer['after']} акций T061 был нужен лимит 46,29 USD, а предложение составило 46,28 USD. Обязательная продажа отклонена, выпущенный резерв и покупки равны нулю. Из трех продаж исполнилась продажа 228 акций T062, давшая {usd(posted['sales'])} USD к расчету. Перенесены 235 акций T061 и 216 акций T063. Новое право T061 составило {usd(posted['earned'])} USD

| Показатель H/1/32 | USD |
| --- | ---: |
| NAV до подачи | {usd(plan['nav'])} |
| Касса на сигнале | {usd(plan['opening'])} |
| Касса после сделок | {usd(posted['cash'])} |
| Выручка и новые права к расчету | {usd(posted['claims'])} |
| Акции по закрытию | {usd(posted['stock'])} |
| NAV по закрытию | {usd(posted['nav_after'])} |
| Доступная касса к сигналу {following['step']} | {usd(following['opening'])} |

Переоценка составила {usd(posted['revaluation'])} USD, сдвиг цены {usd(posted['slippage'])} USD, комиссия {usd(posted['fee'])} USD. С учетом прав изменение NAV равно {usd(posted['nav_after'] - plan['nav'])} USD. Касса сигнала {following['step']} восстановлена по состоянию шага 32. В примере {stopped['model']}/{stopped['budget']}/{stopped['step']} покупки заблокированы при отсутствии гарантии. На {admitted['model']}/{admitted['budget']}/{admitted['step']} обязательные продажи подтверждены и выпущен резерв {usd(admitted['result']['reserve'])} USD. На {empty['model']}/{empty['budget']}/{empty['step']} условия выполнены при нулевом резерве. [Демонстрации](examples.txt), [H/1/32 в JSON](h_1_32.json)

### Что остается при совпадении позиций

На {integer(total)} сопоставимых шагах соседних бюджетов по одному методу количества совпали в {same_assets} случаях. В {cash_gap} из них касса различалась, в том числе в {nonempty} случаях с открытыми позициями. Например, у {witness['model']}/{witness['left_budget']} и {witness['model']}/{witness['right_budget']} на шаге {witness['step']} совпадают количества по {witness['left_positions']} выпускам. Касса равна {usd(witness['left_cash'])} и {usd(witness['right_cash'])} USD, требования - {usd(witness['left_claims'])} и {usd(witness['right_claims'])} USD. Разница стоимости счета составляет {usd(witness['left_nav'] - witness['right_nav'])} USD. Эти цифры отражают ранее пройденные собственные пути обоих бюджетов

Касса на закрытии совпала в {same_cash} сопоставлениях, из них с разными требованиями {cash_claims_gap}. Касса на сигнале совпала в {same_opening} сопоставлениях, из них с разными новыми требованиями {opening_claims_gap}. На шаге 599 число соседних пар с совпавшими окончаниями по акциям равно {terminal_equal}. [Сравнение бюджетов](comparisons.csv), [численные примеры](comparison_examples.csv)

На последнем шаге H/1 остаток состоит из кассы {terminal_cash} USD, требований {usd(terminal['claims'])} USD и акций {usd(terminal['stock'])} USD. Непогашенные требования сохранены у {positive_claim_chains} из {checks['chains']} цепочек. Последнее состояние используется для сравнения по закрытию. Последующий сигнал в этой ленте отсутствует. Рыночный допуск STOP, рыночный результат UNKNOWN. [Условия эксперимента](../../../ADMISSION.md)
"""
