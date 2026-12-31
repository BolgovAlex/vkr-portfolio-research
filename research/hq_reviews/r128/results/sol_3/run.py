"""Офлайн-сверка прав прежнего держателя на месячных стыках S04"""

import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2]))

from r127.results.sol_3.api import units
from r128 import feed

from api import UNKNOWN, rights
from audit import PREFIX, audit


BASELINE = {
    "entries": "entries",
    "sessions": "expected",
    "path_rows": "rows",
    "r127_quotes": "unit_quotes",
    "r127_values": "unit_values",
    "r127_valued_cash_issue": "unit_cash",
}


def check_baseline(report, root):
    control = root / "research/hq_reviews/r127/acceptance/output/paths.csv"
    with control.open(encoding="utf-8", newline="") as stream:
        old = list(csv.DictReader(stream))
    actual = report["monthly"]
    if [r["signal"] for r in old] != [r["signal"] for r in actual]:
        raise ValueError("R127/R128: DIFFERENT_SIGNAL_KEYS")
    for previous, current in zip(old, actual, strict=True):
        if (previous["last"] != current["bridge"]
                or any(int(previous[field]) != current[key] for key, field in BASELINE.items())):
            raise ValueError(f"{current['signal']}: R127_BASELINE_MISMATCH")
    return "MATCH"


def summarize(report, prefix, baseline_status):
    if report["prefix"] != prefix["prefix"]:
        raise ValueError(f"{PREFIX}: PHYSICAL_PREFIX_MISMATCH")
    paths = sum(row["paths"] > 0 for row in report["monthly"])
    return dict(
        scope="R128_US_S04_RETROSPECTIVE_OLD_HOLDER",
        first_signal=report["monthly"][0]["signal"], last_signal=report["monthly"][-1]["signal"],
        last_session=report["monthly"][-1]["bridge"], signals=len(report["monthly"]),
        signals_with_s04=paths, signals_without_s04=len(report["monthly"]) - paths,
        **report["totals"], action_observations=report["sources"],
        same_keys_r127=baseline_status,
        physical_prefix={k: v for k, v in report["prefix"].items() if k != "fingerprint"} | {"status": "MATCH"},
        actual_receipt=UNKNOWN, spendable=UNKNOWN, reinvestment=UNKNOWN,
        historical_access=UNKNOWN, account_posting="STOP", trading="STOP",
    )


def ru_day(value):
    y, m, d = value.split("-")
    return f"{d}.{m}.{y}"


def section(result, report):
    example = next(r for r in report["monthly"] if r["carried_on_unpriced_bridges"])
    return f"""# Право прежнего держателя на месячном стыке S04

Проверены {result['paths']} путей и {result['sessions']} сессий пути на тех же ключах, что в R127. Из {result['signals']} сигналов входы S04 есть у {result['signals_with_s04']}, еще {result['signals_without_s04']} ранних остаются вне покрытия. Состояние нормировано на одну акцию после входного закрытия. Действие этого дня относится к прежнему держателю. На общей сессии право учитывается в старой позиции до входного закрытия новой позиции

| Проверка | Исходное препятствие по R127 | Что установлено в R128 | Остаток |
| --- | ---: | --- | ---: |
| Перенос единицы | {result['r127_basis_paths']} путей | Флаги привязаны к датированным записям. Условия дробления восстановили единицу в {result['basis_resolved_paths']} случаях | {result['r128_basis_paths']} без установленной единицы |
| Условия денежных требований | {result['r127_cash_paths']} с кассовым флагом | Условия закрыты по {result['cash_paths_resolved_by_terms']} путям. Еще у {result['cash_flag_entry_excluded']} флаг относится к событию на дне покупки и не создает права нового покупателя | {result['r128_cash_terms_paths']} путей |

С денежными препятствиями прежнего держателя связаны {result['cash_flag_dates_located']} датированных флагов по путям. Условия восстановлены в {result['cash_terms_resolved']} записях, из них {result['cash_resolved_correction']} по исправлениям и {result['cash_resolved_overlay']} по отдельным условиям выплат. Исправление заменяет соответствующее поле и сохраняется как версия того же события. У {result['basis_resolved_unpriced']} путей с восстановленной единицей котировка на правом крае остается UNKNOWN. Выделение отражено отдельным правом на бумаги преемника. Фактическая поставка UNKNOWN

На прежнюю позицию приходится {result['dividend_candidates']} денежных кандидатов. Установленная сумма есть у {result['known_cash_rights']}, точная плановая дата у {result['known_planned_dates']}. При известных сумме и дате {result['pay_in_another_month']} платежей относятся к другому календарному месяцу. С учетом оставшихся неопределенных строк этот счетчик ограничен сверху {result['pay_in_another_month_upper']} в рамках данной ленты. Пять записей с подтвержденными условиями оставляют сумму на старую позицию UNKNOWN из-за единицы

На общей сессии с назначением новой позиции есть {result['shared_dividends']} денежных кандидатов и {result['shared_cash_rights']} известных прав. У {result['shared_pay_other_month']} из них плановая выплата в другом месяце, верхняя граница с неизвестными {result['shared_pay_other_month_upper']}. Простая склейка якорей создала бы повтор для {result['shared_duplicate_cash_lower']} известных денежных прав. С учетом неопределенных кандидатов верхняя граница {result['shared_duplicate_cash_upper']}. Повтор распознается по выпуску, дате, типу, символу, условиям и первичным статусам. Одновременное изменение единицы и денежное событие без порядка оставляет сумму UNKNOWN. Приведенные границы относятся к записям в подготовленной ленте

На {result['unpriced_bridges_with_carry']} стыках с неизвестной котировкой старого якоря сохранено {result['carried_on_unpriced_bridges']} известных требований. Например, на группе с сигналом {ru_day(example['signal'])} и общим днем {ru_day(example['bridge'])} сохранено {example['carried_on_unpriced_bridges']} право при отсутствии цены. Для передачи сохраняются дата, установленная сумма, плановый срок и открытый статус. Физически отсеченный срез до {ru_day(PREFIX)} воспроизвел состояния {result['physical_prefix']['paths']} прежних путей

Плановый срок не подтверждает зачисление. Фактическое получение, доступная касса, возможность реинвестировать и историческое время доступности UNKNOWN. Проводки и торговые решения STOP
"""


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    if args.repo.resolve() != HERE.parents[4]:
        raise ValueError("Нужен корень частичной копии R128")
    try:
        full = audit(feed, args.data, feed.END, rights, units)
        prefix = audit(feed, args.data, PREFIX, rights, units)
    except OSError:
        raise SystemExit("STOP: не читаются разрешенные блоки номинала или событий S04") from None
    status = check_baseline(full, args.repo)
    summary = summarize(full, prefix, status)
    prose = section(summary, full)
    reasons = [
        dict(kind=kind, ownership=ownership, reason=reason, observations=n)
        for (kind, ownership, reason), n in sorted(full["reasons"].items())
    ]
    progress = [
        dict(reason=reason, event_month=month, count=n)
        for (reason, month), n in sorted(full["stage"].items())
    ]
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("monthly", full["monthly"]), ("events_status", reasons), ("evidence_progress", progress)):
        write_csv(args.out / f"{name}.csv", rows)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (args.out / "section.md").write_text(prose, encoding="utf-8")


if __name__ == "__main__":
    main()
