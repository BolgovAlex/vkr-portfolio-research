"""Публичные счетчики учета R165 и вымышленный пример"""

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

from r165 import feed

import api

FULL_CHECKS = ("step_full_short_0", "wait_full_short_0", "wait_full_short_10")


def example():
    row = feed.account(
        (2, 0, 0), (Q(".05"), Q(".04"), Q(".04")), (Q(0), Q(".09"), Q(".09")), Q(".80")
    )
    return row, feed.descend(row)


def _usd(value):
    value *= 1_000
    return format(Decimal(value.numerator) / Decimal(value.denominator), "f").replace(".", ",")


def section(result, checks, coverage):
    row, plan = example()
    opened = api.start(row, plan)
    half = opened.receivable / 2
    partial, _ = api.resume(opened, received=half, receipt_id="first", quote_bp=10)
    final, _ = api.resume(partial, received=half, receipt_id="rest", quote_bp=10)
    base = _base_table(result, checks)
    stopped = sum(groups["STOP"] for groups in coverage.values())
    idle = sum(groups["IDLE"] for groups in coverage.values())
    exits = sum(groups["EXIT"] for groups in coverage.values())
    full_short = sum(
        group["full_short"] for book in result.values() for status in book.values()
        for group in status.values()
    )
    full_short_controls = sum(
        group[key] for book in checks.values() for status in book.values()
        for group in status.values() for key in FULL_CHECKS
    )
    full_v = [result[book]["FULL"]["V"] for book in feed.BOOKS]
    full_pending = sum(group["pending"] for group in full_v)
    full_half_can_pay = full_pending - sum(group["half_short"] for group in full_v)
    matching_groups = sum(
        group["pending"] == group["wait_pending"]
        and group["half_short"] == checks[book][status][size]["wait_half_short"]
        for book, statuses in result.items() for status, sizes in statuses.items()
        for size, group in sizes.items()
    )
    group_count = len(feed.BOOKS) * len(feed.USABLE) * len(feed.SIZES)
    return f"""# R165. Деньги до и после зачисления по целым заявкам

Подтверждение продаж сохраняет исходную кассу C и списывает проданные акции с позиций. После первой покупки в кассе остается C − (1+f)P₁, где P₁ - номинал первой покупки, f - комиссия с каждой стороны. Стоимость подтвержденных выходов за пределами состава входит в валовую выручку S. Чистое требование L = (1−f)S сохраняется отдельно. Зачисление δ увеличивает кассу на δ и на ту же величину уменьшает требование. Само зачисление сохраняет капитал по сигнальным отметкам

Для второй покупки с номиналом P₂ и надбавкой u в долях нужен дебет D = (1+f)(1+u)P₂. Комиссия второго этапа начисляется на реально оплаченную цену. Проверка при половине выручки сравнивает C − (1+f)P₁ + L/2 с D при u = 0,001. Порог допуска включает полное подтверждение L. Даже при кассе выше D до подтверждения остатка вторая заявка ждет

## Срезы разработки США

За единицу счета взята строка книги и сигнала. В таблице исходный размер V. Случаи с отсутствующей ценой новой цели вынесены в PARTIAL. Из проверки исключены {idle} строк IDLE, {stopped} строк STOP с отсутствующей отметкой старой позиции и {exits} строк EXIT с нулевой целью

| Книга | Статус | Строк | STEP отложена | STEP две покупки | STEP половины хватило бы | WAIT отложена | WAIT половины хватило бы |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
{base}

При исходном размере V половины выручки хватило бы в {full_half_can_pay} из {full_pending} отложенных полных проб STEP. В {matching_groups} из {group_count} групп STEP и WAIT дали одинаковые числа отложенных пакетов и нехваток при половине выручки. При нехватке исходной кассы WAIT переносит всю покупку на второй этап. При одинаковых итоговых количествах STEP экономит надбавку с комиссией на первую часть, u(1+f)P₁. Итоговые количества у двух правил взяты из их собственных расчетов

На исходном и двух условных размерах счетов число нехваток после полного зачисления у STEP при 10 б.п. равно {full_short}. Сумма счетчиков остальных трех проверок полной оплаты (STEP при 0 б.п., WAIT при 0 и 10 б.п.) равна {full_short_controls}. Проверки при двух ценах начаты из одного промежуточного состояния каждой пробы. Разность итоговых капиталов между нулем и 10 б.п. составляет 0,001(1+f)P₂

## Вымышленный счет на 1 000 USD

Из 100 USD начальной кассы первая покупка списывает {_usd((1 + feed.F) * plan["P1"])} USD, включая комиссию. Две старые акции проданы. Вместе с подтвержденным выходом выручка к получению составляет {_usd(opened.receivable)} USD. После ее половины свободно {_usd(partial.cash)} USD, еще {_usd(partial.receivable)} USD остаются требованием. Этой кассы хватило бы на второй дебет {_usd((1 + feed.F) * (1 + feed.S) * plan["P2"])} USD при 10 б.п. Разрешение появляется после подтверждения остатка. По завершении свободная касса {_usd(final.cash)} USD, совокупная комиссия {_usd(final.commission)} USD, в каждой из двух новых позиций по две акции. Повтор той же проводки из сохраненного состояния сохраняет кассу и количество акций. Отсутствие сведений о новом зачислении при открытом требовании дает UNKNOWN_RECEIPT, подтвержденная задержка без нового платежа дает WAIT_RECEIPT

Вывод относится к разовым пакетам на условных отметках сигнала и заданному правилу полного зачисления. Для переноса на брокерское исполнение нужны подтверждение доступности денег, фактического исполнения и его цены
"""


def _base_table(result, checks):
    lines = []
    for book in feed.BOOKS:
        for status in feed.USABLE:
            group = result[book][status]["V"]
            control = checks[book][status]["V"]
            lines.append(
                f"| {book} | {status} | {group['n']} | {group['pending']} | {group['both']} | "
                f"{group['pending'] - group['half_short']} | {group['wait_pending']} | "
                f"{group['wait_pending'] - control['wait_half_short']} |"
            )
    return "\n".join(lines)


def main(out, data):
    rows = feed.panel(Path(data))
    result, checks, coverage = api.audit(rows)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    summary = dict(result=result, checks=checks, coverage=coverage)
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(result, checks, coverage), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[2:])
