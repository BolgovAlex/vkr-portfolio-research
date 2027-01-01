"""Воспроизводимая сводка и фрагмент ВКР для Sol 3 R166"""

import json
import sys
from decimal import Decimal
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py ROOT OUT DATA")
    sources = Path(sys.argv[1]).resolve() / "research" / "hq_reviews"
else:
    sources = HERE.parents[2]
sys.path.insert(0, str(sources))
sys.path.insert(0, str(HERE))

from r166 import feed

import api


def example():
    row = feed.account(
        (2, 0, 0), (Q(".05"), Q(".04"), Q(".04")), (0, Q(".09"), Q(".09")),
        Q(".70"), ((Q(".06"), 0), (Q(".04"), Q(".05"))),
    )
    return row, feed.package(row)


def _usd(value):
    value *= 1_000
    return format(Decimal(value.numerator) / Decimal(value.denominator), "f").replace(".", ",")


def _table(result, checks, bp):
    lines = []
    for book in feed.BOOKS:
        for mode in feed.MODES:
            group = result[book][mode][str(bp)]
            control = checks[book][mode][str(bp)]
            counts = " | ".join(str(group[key]) for key in api.FIELDS)
            lines.append(f"| {book} | {mode} | {counts} | {control['cash20']} |")
    return "\n".join(lines)


def section(result, checks):
    row, plan = example()
    u = (Q(".04"), Q(".03"))
    bounds = api.cash_bounds(row, plan, feed.PRIMARY)
    first = api.start(row, plan, mode="LIMIT", bp=feed.PRIMARY, nominals=u)
    half = first.receivable / 2
    partial, _ = api.resume(first, received=half, receipt_id="part", quote_bp=10)
    final, _ = api.resume(partial, received=half, receipt_id="rest", quote_bp=10)

    primary = str(feed.PRIMARY)
    limit = [result[book]["LIMIT"][primary] for book in feed.BOOKS]
    strict = [result[book]["TARGET"][primary] for book in feed.BOOKS]
    scope = sum(group["n"] for group in limit)
    buys = sum(group["buys"] for group in limit)
    pending = sum(group["pending"] for group in limit)
    half_short = sum(group["half_short"] for group in limit)
    strict_buys = sum(group["buys"] for group in strict)
    strict_pending = sum(group["pending"] for group in strict)
    strict_half_short = sum(group["half_short"] for group in strict)
    short_full = sum(
        group["full_short"] for by_mode in result.values() for by_bp in by_mode.values()
        for group in by_bp.values()
    )
    return f"""# R166. Касса при неизвестном номинале прежней позиции

Пусть cⱼ - верхняя граница старого номинала, uⱼ - его значение в модели, 0 ≤ uⱼ ≤ cⱼ, U = Σcⱼ. Исходная касса равна C + U − Σuⱼ. По допущению модели разность U − Σuⱼ входит в исходный остаток кассы после округления. Подтверждение продаж сохраняет кассу и создает чистое требование L = (1−f)S, где S включает продажи известных акций и подтвержденные выходы. Первая покупка уменьшает кассу на (1+f)P₁. Зачисление x увеличивает кассу на x и уменьшает требование до L − x

Вторая покупка требует списания D₂ = (1+f)(1+s)P₂ по верхней цене. При x < L продолжение запрещено, даже если доступная касса покрывает D₂. При полном зачислении итоговая касса равна a + U − Σuⱼ, где a = C − (1+f)P₁ + L − D₂. Касса на каждой фиксированной стадии лежит между своей границей при всех uⱼ = cⱼ и этой границей плюс U. Обе границы достижимы в модели. Совокупная комиссия включает fS, fP₁ и комиссию с реально оплаченной цены второй покупки

При верхней цене второй покупки капитал после завершения равен B₀ + Σuⱼrⱼ, где B₀ = 1 − f(P₁ + P₂ + S) − s(1+f)P₂. При |rⱼ| ≤ h точный диапазон от B₀ − hU до B₀ + hU. Если цена второго этапа варьирует в пределах допуска, нижняя граница та же, верхняя увеличивается на s(1+f)P₂ из-за экономии при нулевой надбавке. Минимум кассы и минимум капитала достижимы одновременно при uⱼ = cⱼ и всех rⱼ = −h. При h = 0 и фиксированной цене капитал одинаков при всех uⱼ

После полной оплаты и зачисления капитал состоит из кассы и акций. Худшая доля свободной кассы равна a/(B₀ + hU) при верхней цене второй покупки и uⱼ = cⱼ, rⱼ = +h. Именно рост отметок увеличивает знаменатель при той же минимальной кассе. Условие a ≥ 0,2(B₀ + hU) совпадает с ограничением на акции K + (1+h)U ≤ 0,8(B₀ + hU). Касание дает ровно 20%

## Применение к прежним остановкам

Проверены все {scope} остановок R165. Для каждой строки сохраняется пакет, рассчитанный под 1%, при проверке пяти уровней переоценки. В таблице основная проверка при ±1%. Нехватки при половине и полной выручке считаются среди допущенных пакетов со второй оплатой, контроль 20% - среди допущенных покупок

| Книга | Режим | Строк | Допуски | Действия | Покупки | Вторая оплата | Нехватка при половине | Нехватка при полной | Касса от 20% |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{_table(result, checks, feed.PRIMARY)}

При ±1% в LIMIT допущено {buys} покупок, из них {pending} со второй оплатой. При верхней цене половины выручки не хватило бы в {half_short} из {pending} случаев. В TARGET допущено {strict_buys} покупок, половины выручки не хватило бы в {strict_half_short} из {strict_pending} случаев со второй оплатой. После полной выплаты счетчик нехваток равен {short_full} по всем уровням. Во всех допущенных покупках при ±1% гарантированная доля кассы при завершении составляет не менее 20%. Допуски LIMIT включают пакеты с отступлением от целевых долей

## Вымышленный счет на 1 000 USD

У одной замороженной позиции цель нулевая. Пакет выполняет LIMIT, проверка TARGET его отклоняет. Верхняя граница замороженного номинала {_usd(row["U"])} USD, заданный для примера номинал {_usd(sum(u))} USD. Разница {_usd(row["U"] - sum(u))} USD уже входит в начальную кассу. Первая оплата списывает {_usd((1 + feed.F) * plan['P1'])} USD, после нее доступно {_usd(first.cash)} USD. После зачисления половины чистой выручки доступно {_usd(partial.cash)} USD и еще {_usd(partial.receivable)} USD к получению. Второй дебет {_usd(bounds.debit2)} USD покрыт кассой, но по правилу ждет полного зачисления. Повтор подтверждения той же проводки сохраняет остатки и позиции. После завершения доступно {_usd(final.cash)} USD, общая комиссия равна {_usd(final.commission)} USD

При верхней цене второй покупки конечная касса для этого пакета лежит от {_usd(bounds.after_second[0])} до {_usd(bounds.after_second[1])} USD. При ±1% капитал лежит от {_usd(bounds.capital[0])} до {_usd(bounds.capital[1])} USD. Эти диапазоны зависят от заданной верхней границы номинала. При отсутствии такой границы вывод для реального счета имеет статус UNKNOWN. Данные разработки дают условный допуск пакета при заданных ценах, полном исполнении и зачислении, без вывода о рыночном результате
"""


def main(out, data):
    rows = feed.panel(Path(data))
    result, checks = api.audit(rows)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    summary = dict(result=result, checks=checks)
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(**summary), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[2:])
