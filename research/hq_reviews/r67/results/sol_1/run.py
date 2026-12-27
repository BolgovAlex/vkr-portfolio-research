"""Статическая опись R25 и отдельные искусственные проверки E и C"""

import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys
from typing import Any


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import policy
from cases import artificial_cases
from static_checks import study


BASE = "55c46ddf45a8c58dd33cad91bcb1a2587fcdd8b1"
SOURCE_MANIFEST = "research/hq_reviews/r58/inputs/manifest.csv"
MICRO = 1_000_000


def verify_inputs(root):
    versions = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        actual = sha256((root / relative).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"{relative} - другой SHA-256")
        versions[relative] = actual
    with (root / SOURCE_MANIFEST).open(newline="", encoding="utf-8") as file:
        pinned = {row["path"]: row["sha256"] for row in csv.DictReader(file)}
    for relative, actual in versions.items():
        if relative.startswith("research/hq_reviews/r25/") and pinned.get(relative) != actual:
            raise ValueError(f"{relative} - хеш расходится с исходной описью")
    return versions


def dump_table(path, rows):
    if rows:
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: value if value is not None else "UNKNOWN" for key, value in row.items()} for row in rows)


def dump_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def display(number, places=2):
    if number is None:
        return "UNKNOWN"
    exact = F(number)
    with localcontext() as context:
        context.prec = 70
        rendered = format(D(exact.numerator) / D(exact.denominator), f",.{places}f")
    return rendered.replace(",", "\u00a0").replace(".", ",")


def usd(micro, places=2):
    return display(micro / F(MICRO), places) if micro is not None else "UNKNOWN"


def quote(cents):
    return display(F(cents, 100)) if cents is not None else "UNKNOWN"


def dated(day):
    return ".".join(reversed(day.split("-")))


def whole_totals(signals):
    return {field: sum(row[field] for row in signals) for field in signals[0] if field != "signal"}


def section(totals, exit_rows, synthetic):
    first, first_inactive, final = exit_rows[0], exit_rows[1], exit_rows[-1]
    end_rows = []
    for row in exit_rows:
        role = "Активный выпуск" if row["active"] else "Выход при остатке"
        result = {"PASS": "Проходит", "FAIL": "Условие не проходит", "UNKNOWN": "UNKNOWN"}[row["price_condition"]]
        end_rows.append("| " + " | ".join([
            dated(row["signal"]), dated(row["execution"]), role, quote(row["mark_cents"]), quote(row["sell_limit_cents"]),
            quote(row["close_cents"]), result,
        ]) + " |")
    cases = {item["case"]: item for item in synthetic["variants"]}
    timely, delayed = synthetic["settlement"]
    change = synthetic["marked"]
    return f"""# Когда для контрольного портфеля нужна отметка прежней позиции

Равнодолевой контроль E каждый месяц заново задает по 5% капитала после комиссии на выпуск, сохраняя свой счет, целые акции и обязательные выходы. Денежный контроль C держит средства без процента. На сигнале обязательны отметки активного состава и всех положительных остатков. Для выбывшей акции при доказанном нулевом остатке отметка не входит в расчет. При положительном остатке она нужна для сверки NAV и лимита обязательной продажи. Неизвестный остаток не позволяет сделать вывод о нулевой позиции

## Покрытие отметок и ценовое условие выхода

| Ключи выпуска и сигнала | Всего | Допущено | Пропущено |
| --- | ---: | ---: | ---: |
| Вся опись | {totals["known"]} | {totals["admitted"]} | {totals["missing"]} |
| Активный состав | {totals["active"]} | {totals["active_admitted"]} | {totals["active_missing"]} |
| Ранее активные, возможен прежний остаток | {totals["possible_prior_holding"]} | {totals["possible_prior_holding_admitted"]} | {totals["possible_prior_holding_missing"]} |
| Из них сейчас неактивные | {totals["inactive_prior_holding"]} | {totals["inactive_prior_holding_admitted"]} | {totals["inactive_prior_holding_missing"]} |
| Возвращение после одного или нескольких сигналов вне состава | {totals["reentered"]} | {totals["reentered_admitted"]} | {totals["reentered_missing"]} |

Классы пересекаются. Возможный прежний остаток означает, что выпуск входил в состав хотя бы на одном более раннем сигнале. Единственная недопущенная отметка относится к {final["security_id"]} на {dated(final["signal"])}. Последний активный сигнал выпуска - {dated(first["signal"])}

| Сигнал | Сессия исполнения | Роль выпуска | Отметка, USD | Лимит продажи, USD | Условное Close, USD | Условие по цене |
| --- | --- | --- | ---: | ---: | ---: | --- |
{chr(10).join(end_rows)}

Продажа допустима по цене, если следующее условное Close не ниже 95% отметки сигнала с округлением лимита вверх до цента. На первом неактивном сигнале {dated(first_inactive["signal"])} цена {quote(first_inactive["close_cents"])} USD выше лимита {quote(first_inactive["sell_limit_cents"])} USD. Цена удовлетворяет условию на всех пяти неактивных сигналах до {dated(final["signal"])}. При обязательной заявке на весь остаток и полном исполнении по допустимому Close положительная позиция исчезает уже на закрытии {dated(first_inactive["execution"])}. Без повторного входа в состав она остается нулевой. Это утверждение относится к состоявшемуся модельному переходу с полными входами

При остановке до сессии, отсутствии заявки или частичном исполнении требуется отдельное подтверждение остатка. Фактическая продажа по этой описи остается неизвестной. На {dated(final["signal"])} цена сигнала и допустимое закрытие следующей сессии неизвестны. Для собственного счета с ненулевым остатком это блокирует решение, а доказанный нулевой остаток снимает зависимость от обеих цен

## Искусственный пример заявки и расчетов

На искусственном счете E предложение продать 80 выбывающих акций {synthetic["old"]} получает лимит {quote(cases["PASS_LIMIT"]["sell_limit_cents"])} USD. При Close {quote(cases["PASS_LIMIT"]["close_cents"])} USD модель исполняет все 80 акций и записывает {usd(cases["PASS_LIMIT"]["unsettled_micro"], 4)} USD к расчету. При том же пакете и Close {quote(cases["REFUSE_LIMIT"]["close_cents"])} USD объем исполнения равен нулю, на счете остаются 80 акций и неисполненный обязательный выход. При пропуске отметки сигнала решение имеет статус UNKNOWN до запроса закрытия. Последняя известная позиция в этом варианте также составляет 80 акций

На отдельной переоценке той же прежней позиции повышение ее отметки с {quote(change["original_mark_cents"])} до {quote(change["revised_mark_cents"])} USD меняет лимит ее продажи с {quote(change["original_limit_cents"])} до {quote(change["revised_limit_cents"])} USD. Через NAV и кассовое ограничение меняется заявка на другой выпуск {change["other_security_id"]} с {change["original_order_shares"]} до {change["revised_order_shares"]} акций. Резерв меняется с {usd(change["original_reserve_micro"])} до {usd(change["revised_reserve_micro"])} USD

| Срок освобождения той же выручки | Свободная касса, USD | Выручка в расчете, USD | Резерв покупки, USD | Акций в подаче |
| --- | ---: | ---: | ---: | ---: |
| {dated(timely["release"])}, до сигнала | {usd(timely["cash_micro"], 4)} | {usd(timely["unsettled_micro"], 4)} | {usd(timely["reserve_micro"], 6)} | {timely["buy_shares"]} |
| {dated(delayed["release"])}, после сигнала | {usd(delayed["cash_micro"], 4)} | {usd(delayed["unsettled_micro"], 4)} | {usd(delayed["reserve_micro"], 6)} | {delayed["buy_shares"]} |

Оба искусственных снимка на {dated(timely["signal"])} имеют те же цены, остатки и NAV {usd(timely["nav_micro"], 4)} USD. До освобождения {usd(timely["proceeds_micro"], 4)} USD входят в NAV как ожидаемая выручка. При свободной кассе {usd(delayed["cash_micro"])} USD целые покупки после общей отсечки исчезают. После освобождения исходный резерв {usd(timely["raw_reserve_micro"], 6)} USD обеспечен. Это проверка расчетной механики на вымышленных состояниях. Сравнение доходности E и C на рынке требует отдельных завершенных счетов
"""


def main(root, output):
    versions = verify_inputs(root)
    output.mkdir(parents=True, exist_ok=False)
    receipt: dict[str, Any] = dict(
        base_revision=BASE, input_sha256=versions, scope="STATIC_INPUTS_AND_SYNTHETIC_ONLY",
        year={"status": "NOT_GRANTED"},
        strict={"status": "STOP", "first_unavailable_session": "2020-03-02"},
        empirical_control_results={"status": "UNKNOWN"},
    )
    try:
        signals, keys, exit_rows = study(root)
    except policy.Refusal as issue:
        receipt.update(status=issue.status, issues=[dict(key=issue.key, reason=issue.reason)])
        dump_json(output / "receipt.json", receipt)
        return
    totals = whole_totals(signals)
    synthetic = artificial_cases()
    dump_table(output / "signals.csv", signals)
    dump_table(output / "signal_keys.csv", keys)
    dump_table(output / "exit_conditions.csv", exit_rows)
    dump_table(output / "synthetic_exit_variants.csv", synthetic["variants"])
    dump_table(output / "synthetic_settlement.csv", synthetic["settlement"])
    dump_json(output / "synthetic_fixture.json", synthetic)
    receipt.update(
        status="OK", totals=totals, exit_price_test={
            "known_conditions": sum(row["price_condition"] != "UNKNOWN" for row in exit_rows),
            "confirmed_sale": "UNKNOWN", "first_inactive_price_pass_signal": exit_rows[1]["signal"],
            "final_missing_mark": exit_rows[-1]["signal"],
        }, synthetic_statuses={
            row["case"]: row["response"].get("decision", row["response"])["status"] for row in synthetic["cases"]
        },
    )
    dump_json(output / "receipt.json", receipt)
    (output / "section.md").write_text(section(totals, exit_rows, synthetic), encoding="utf-8")


if __name__ == "__main__":
    root_arg, output_arg = map(Path, sys.argv[1:])
    main(root_arg, output_arg)
