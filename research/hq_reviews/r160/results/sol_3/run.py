"""Диагностика переноса на шести общих вымышленных ориентирах"""

import json
from pathlib import Path
import sys


def state(book):
    return dict(name=book.name, qty=book.qty, cash=book.cash, pending=book.pending,
                rights=book.rights, nav=book.nav)


def fill_result(s, p, variant, execution):
    from api import advance
    from r160 import feed

    if execution is None:
        return {"status": "SKIP", "reason": "Нет приказа на уменьшаемой стороне"}

    sold, bought = execution
    next_book, ledger = advance(s, p, sold, bought)
    _, dividends, _, _ = feed.following(s)
    return dict(
        status="RELEASE" if sold == p.sell else "WAIT",
        sold=sold,
        bought=bought,
        ledger=ledger,
        next_book=state(next_book),
        duplicate_old_rights_nav_error=s.rights,
        ordered_qty_rights_nav_error=feed.value(dividends, p.q) - ledger["new_rights"],
    )


def run_case(s):
    from r160 import feed

    reference = feed.reference(s)
    if reference is None:
        return {"status": "EMPTY", "initial": state(s)}
    executions = {v: feed.fills(reference, v) for v in feed.VARIANTS}
    variants = {}
    for variant, filled in executions.items():
        try:
            variants[variant] = fill_result(s, reference, variant, filled)
        except (ValueError, ArithmeticError) as exc:
            variants[variant] = {"status": "STOP", "reason": str(exc)}
    status = "STOP" if any(v["status"] == "STOP" for v in variants.values()) else "OK"
    return dict(status=status, initial=state(s), reference=reference.q, variants=variants)


def dollars(amount):
    from r160.feed import USD

    whole, remainder = divmod(abs(amount), USD)
    sign = "−" if amount < 0 else ""
    integer = f"{whole:,}".replace(",", " ")
    decimals = f",{remainder:09d}".rstrip("0") if remainder else ""
    return sign + integer + decimals


def section(summary):
    if summary.get("status") == "STOP":
        return "# Перенос исполненного TEST-счета\n\nSTOP - " + summary["reason"] + "\n"

    lines = [
        "# Перенос исполненного TEST-счета между сигналами",
        "",
        "Все суммы ниже в USD. Входящая стоимость включает акции, свободную кассу, "
        "прежнюю выручку к расчету и признанные права. Покупки оплачиваются только "
        "из свободной кассы. Если хотя бы одна продажа недовыполнена, покупки "
        "остаются заблокированы и сохраняется фактически оставшийся состав",
        "",
        "После исполнения количество равно входящему остатку минус проданные "
        "плюс купленные акции. Из свободной кассы вычитается полный расход "
        "с учетом комиссии и цены исполнения. Прежняя выручка, старые права и чистая "
        "выручка этого пакета зачисляются между сигналами. Они переходят в кассу "
        "из уже учтенных активов. Новые права по дивидендам начисляются на "
        "фактические остатки и остаются требованиями на новом сигнале",
        "",
        "При старых отметках продажа и покупка меняют только форму активов, "
        "поэтому NAV после исполнений равен входящему NAV за вычетом комиссии "
        "и проскальзывания. Между сигналами прибавляются переоценка фактически "
        "оставшихся акций и новые права. Изменение NAV точно равно "
        "− комиссия − проскальзывание + переоценка + новые права",
        "",
        "Общий ориентир каждого из шести случаев задает пакет для сверки учета. "
        "`full` означает полное исполнение, `short_buy` - недокупку одной акции, "
        "`short_sale` - нехватку одной продажи и блокировку покупок. "
        "При отсутствии приказа на нужной стороне сценарий помечен SKIP",
        "",
        "| Случай | Исполнение | Исходная касса | Касса до зачислений | "
        "Касса нового сигнала | Издержки | Переоценка | Новые права | Изменение NAV |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    tested = []
    for name, result in summary["result"].items():
        if "variants" not in result:
            lines.append(f"| {name} | {result['status']} | - | - | - | - | - | - | - |")
            continue
        initial = result["initial"]
        for variant, fill in result["variants"].items():
            if "ledger" not in fill:
                lines.append(
                    f"| {name} | {variant}, {fill['status']} | {dollars(initial['cash'])} "
                    "| - | - | - | - | - | - |"
                )
                continue
            entry = fill["ledger"]
            tested.append((name, variant, fill))
            lines.append(
                f"| {name} | {variant}, {fill['status']} | {dollars(initial['cash'])} | "
                f"{dollars(entry['free'])} | {dollars(fill['next_book']['cash'])} | "
                f"{dollars(entry['fee'] + entry['slip'])} | {dollars(entry['revaluation'])} | "
                f"{dollars(entry['new_rights'])} | {dollars(entry['next_nav'] - initial['nav'])} |"
            )

    delayed = summary["result"].get("delayed", {}).get("variants", {}).get("full", {})
    if "ledger" in delayed:
        initial = summary["result"]["delayed"]["initial"]
        entry = delayed["ledger"]
        lines += [
            "",
            f"В delayed на входе {dollars(initial['cash'])} USD доступной кассы "
            f"при NAV {dollars(initial['nav'])} USD. После покупки остается "
            f"{dollars(entry['free'])} USD. На следующем сигнале зачисляются "
            f"{dollars(initial['pending'])} USD прежней выручки, "
            f"{dollars(initial['rights'])} USD старых прав и "
            f"{dollars(entry['credit'])} USD чистой выручки этого пакета. "
            f"Касса становится {dollars(delayed['next_book']['cash'])} USD, "
            f"а {dollars(entry['new_rights'])} USD новых прав остаются требованием",
        ]

    lines += [
        "",
        "Если при выплате сохранить уже погашенное прежнее право в стоимости, "
        "ошибка NAV на следующем сигнале равна сумме этого права. Если новые права "
        "посчитать по заказанному портфелю, ошибка возникает в момент начисления. "
        "Ее величина равна разности требований по заказанному и фактическому составам. "
        "Новая свободная касса от этой второй ошибки не меняется",
        "",
        "| Случай | Исполнение | Ошибка NAV от повторного права | "
        "Ошибка NAV от количества в заявке |",
        "| --- | --- | ---: | ---: |",
    ]
    for name, variant, fill in tested:
        old = fill["duplicate_old_rights_nav_error"]
        new = fill["ordered_qty_rights_nav_error"]
        if old or new:
            lines.append(f"| {name} | {variant} | {dollars(old)} | {dollars(new)} |")

    over = [
        (name, variant, fill["ledger"])
        for name, variant, fill in tested
        if fill["ledger"]["over_total"] or fill["ledger"]["over_issues"]
    ]
    if over:
        lines += [
            "",
            "При WAIT остаток может сохранить превышение лимита. Его состав "
            "передается на следующий сигнал по фактическому исполнению",
            "",
        ]
        for name, variant, ledger in over:
            issues = ", ".join(ledger["over_issues"]) or "предел общей доли акций"
            lines.append(f"- {name}, {variant} - {issues}")
    lines += [
        "",
        "В граничном тесте на входе edge из двух акций U1 в заявке на продажу "
        "продана одна. "
        "Две оставшиеся акции на 1 000 USD превышают 10% NAV после сделок, "
        "равного 9 999,0005 USD. Обе акции переносятся в новый счет. "
        "Дополнительная покупка при таком исполнении отклоняется",
        "",
        "Ориентиры описывают перенос при заданном исполнении TEST. "
        "Выбор второго пакета выполняется отдельно на новом состоянии. "
        "Реальные сроки расчетов, фактическое исполнение и годовой риск остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, summary):
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(root, out):
    if out.resolve().is_relative_to(root.resolve()):
        raise SystemExit("Выход должен быть вне рабочей копии")
    out.mkdir()
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(root / "research" / "hq_reviews")]
    from r160 import feed

    result = {}
    try:
        cases = feed.cases()
    except ValueError as exc:
        write(out, {"result": result, "status": "STOP", "reason": str(exc)})
        return 1
    for s in cases:
        try:
            result[s.name] = run_case(s)
        except (ValueError, ArithmeticError) as exc:
            result[s.name] = {"status": "STOP", "reason": str(exc)}
    write(out, {"result": result})
    return int(any(case["status"] == "STOP" for case in result.values()))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py REPO OUT")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
