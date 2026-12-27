"""Воспроизведение примеров R76 на закрепленном календаре и искусственных начислениях"""

import argparse
import csv
from collections import Counter
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path


ROLE = Path("research/hq_reviews/r76/results/sol_3")
BASE_COMMIT = "ceceda5ab2e20e6132dc6ae6d36cf548f5961aba"
CALENDAR = Path("research/hq_reviews/r71/layout/sessions.csv")
BASE_INPUTS = (
    CALENDAR,
    Path("research/hq_reviews/r74/M04_PROTOCOL.md"),
    Path("research/hq_reviews/r74/M04_PREPARATION.md"),
    Path("research/hq_reviews/r76/HQ_REVIEW_R76.md"),
    Path("research/hq_reviews/r76/CONTRACT.md"),
)
MICRO = 1_000_000


def load_adapter():
    path = Path(__file__).with_name("adapter.py")
    spec = importlib.util.spec_from_file_location("r76_sol3_adapter", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


adapter = load_adapter()


def read_inputs(root):
    manifest = root / "research/hq_reviews/r76/role.sha256"
    pinned = {
        path: digest
        for digest, path in (line.split(maxsplit=1) for line in manifest.read_text(encoding="utf-8").splitlines())
    }
    hashes = {}
    for path in BASE_INPUTS:
        hashes[path.as_posix()] = sha256((root / path).read_bytes()).hexdigest()
        if hashes[path.as_posix()] != pinned[path.as_posix()]:
            raise ValueError(f"source hash differs: {path}")

    with (root / CALENDAR).open(newline="", encoding="utf-8") as source:
        calendar = tuple(row["date"] for row in csv.DictReader(source))
    if calendar != adapter.SESSIONS:
        raise ValueError("adapter calendar differs from the pinned CSV")

    cases_path = ROLE / "cases.json"
    cases_bytes = (root / cases_path).read_bytes()
    hashes[cases_path.as_posix()] = sha256(cases_bytes).hexdigest()
    cases = json.loads(cases_bytes)
    if cases["scope"] != "SYNTHETIC_ONLY":
        raise ValueError("fixture must be SYNTHETIC_ONLY")
    return calendar, cases, {"base_commit": BASE_COMMIT, "sha256": hashes}


def build_book(calendar, tranches, book, model, regime):
    payments = book["payments"]
    events = [
        {**tranche, "paid": payments[tranche["key"]]}
        for tranche in tranches
        if tranche["key"] in payments
    ]
    earned, paid = Counter(), Counter()
    for event in events:
        earned[event["earned"]] += event["amount_micro"]
        if event["paid"] is not None:
            paid[event["paid"]] += event["amount_micro"]

    rows = []
    cumulative_earned = 0
    open_rights = 0
    for date in calendar:
        daily_earned, daily_paid = earned[date], paid[date]
        cumulative_earned += daily_earned
        open_rights += daily_earned - daily_paid
        base = book["base_terminal_micro"] if date == calendar[-1] else adapter.START_MICRO
        rows.append({
            "date": date,
            "earned_micro": daily_earned,
            "paid_micro": daily_paid,
            "rights_micro": open_rights,
            "nav_micro": base + cumulative_earned,
        })
    return {"op": "claims", "model": model, "regime": regime, "complete": True, "rows": rows}, events


def ratio_or_none(numerator, denominator):
    return str(Fraction(numerator, denominator)) if denominator else None


def wait_bounds(calendar, events):
    positions = {date: index for index, date in enumerate(calendar)}
    audit = []
    completed_exposure = completed_amount = censored_amount = exposure = 0
    for event in events:
        start = positions[event["earned"]]
        paid = event["paid"]
        stop = positions[paid] if paid is not None else len(calendar)
        if stop < start:
            raise ValueError(f"payment precedes accrual: {event['key']}")
        amount = event["amount_micro"]
        duration = stop - start
        area = amount * duration
        exposure += area
        if paid is None:
            censored_amount += amount
        else:
            completed_amount += amount
            completed_exposure += area
        audit.append({
            **event,
            "closes_counted": duration,
            "capital_days_micro": area,
            "censored": paid is None,
        })
    lower = ratio_or_none(exposure, completed_amount + censored_amount)
    exact_status = "UNDEFINED" if lower is None else "OK"
    if censored_amount:
        exact_status = "UNKNOWN"
    return {
        "events": audit,
        "capital_days_from_events_micro": exposure,
        "censored_micro": censored_amount,
        "paid_only_mean_sessions": ratio_or_none(completed_exposure, completed_amount),
        "mean_wait_lower_sessions": lower,
        "mean_wait_upper_sessions": None if censored_amount else lower,
        "exact_wait_status": exact_status,
    }


def compare_terminal(left_nav, right_nav, left_rights, right_rights):
    accrued = left_nav - right_nav
    correction = left_rights - right_rights
    paid = accrued - correction
    if accrued * paid < 0:
        order = "REVERSED"
    elif accrued != paid and (accrued == 0 or paid == 0):
        order = "TIE_AT_BOUNDARY"
    else:
        order = "SAME"
    return {
        "accrual_gap_micro": accrued,
        "payment_only_gap_micro": paid,
        "omission_gap_micro": correction,
        "accrual_gap_bp": str(Fraction(accrued * adapter.BP, adapter.START_MICRO)),
        "payment_only_gap_bp": str(Fraction(paid * adapter.BP, adapter.START_MICRO)),
        "omission_gap_bp": str(Fraction(correction * adapter.BP, adapter.START_MICRO)),
        "order": order,
    }


def illustrate_future(cases, results):
    spec = cases["future_example"]
    book = results[spec["model"]]
    wait = book["waiting"]
    event = next(event for event in wait["events"] if event["key"] == spec["key"])
    if not event["censored"] or event["amount_micro"] != wait["censored_micro"]:
        raise ValueError("future example requires one censored positive tranche")
    after = spec["sessions_after_last"]
    extra_closes = after - 1
    if extra_closes < 0:
        raise ValueError("hypothetical payment must be after the last close")
    exposure = wait["capital_days_from_events_micro"] + event["amount_micro"] * extra_closes
    return {
        **spec,
        "amount_micro": event["amount_micro"],
        "wait_sessions_if_paid": event["closes_counted"] + extra_closes,
        "mean_wait_sessions_if_paid": ratio_or_none(exposure, book["claims"]["earned_micro"]),
    }


def calculate(calendar, cases):
    requests, books = {}, {}
    for model, spec in cases["books"].items():
        request, events = build_book(calendar, cases["tranches"], spec, model, cases["regime"])
        claims = adapter.process(request)
        if claims["status"] != "OK":
            raise ValueError(f"synthetic book {model}: {claims}")
        waiting = wait_bounds(calendar, events)
        if waiting["capital_days_from_events_micro"] != claims["capital_days_micro"]:
            raise ValueError(f"stock and event exposure differ: {model}")
        if waiting["censored_micro"] != claims["terminal_rights_micro"]:
            raise ValueError(f"terminal stock and open tranches differ: {model}")
        requests[model] = request
        books[model] = {"claims": claims, "waiting": waiting}
    pairs = {}
    for left, right in (("B", "H"), ("B", "M")):
        pairs[f"{left}-{right}"] = compare_terminal(
            requests[left]["rows"][-1]["nav_micro"],
            requests[right]["rows"][-1]["nav_micro"],
            books[left]["claims"]["terminal_rights_micro"],
            books[right]["claims"]["terminal_rights_micro"],
        )
    results = {
        "scope": cases["scope"],
        "market_admission": "NOT_GRANTED",
        "transitions": len(calendar),
        "first_date": calendar[0],
        "terminal_date": calendar[-1],
        "start_micro": adapter.START_MICRO,
        "books": books,
        "pairs": pairs,
        "future_example": illustrate_future(cases, books),
    }
    return requests, results


def error_examples(request):
    prefix_end = adapter.SESSIONS.index("2020-02-03") + 1
    prefix = {**request, "complete": False, "rows": request["rows"][:prefix_end]}
    first = {**request["rows"][0], "rights_micro": request["rows"][0]["rights_micro"] + 1}
    broken = {**request, "rows": [first]}
    return {
        "incomplete_prefix": {"request": prefix, "response": adapter.process(prefix)},
        "contradictory_first_close": {"request": broken, "response": adapter.process(broken)},
    }


def number(value, digits=2):
    return f"{Fraction(value):.{digits}f}".replace(".", ",")


def usd(micro, digits=2):
    return number(Fraction(micro, MICRO), digits)


def section(result):
    books = result["books"]
    book_rows = []
    for model, book in books.items():
        stats = book["claims"]
        book_rows.append(
            f"| {model} | {usd(stats['earned_micro'])} | {usd(stats['paid_micro'])} | "
            f"{usd(stats['terminal_rights_micro'])} | {stats['days_open']} | "
            f"{usd(stats['capital_days_micro'])} | {number(stats['mean_rights_bp'], 6)} |"
        )
    pair_rows = []
    for name, pair in result["pairs"].items():
        pair_rows.append(
            f"| {name} | {usd(pair['accrual_gap_micro'])} | {number(pair['accrual_gap_bp'])} | "
            f"{usd(pair['payment_only_gap_micro'])} | {number(pair['payment_only_gap_bp'])} | "
            f"{usd(pair['omission_gap_micro'])} | {number(pair['omission_gap_bp'])} |"
        )
    waits = books["B"]["waiting"]
    first, next_close, _, pending = waits["events"]
    future = result["future_example"]
    late_paid = books["H"]["waiting"]["events"][-1]
    return "\n".join([
        "## Дивидендные права, выплаты и порядок конечных стоимостей",
        "",
        f"На искусственных данных по {result['transitions']} закрытиям проверим, "
        "как срок выплаты влияет на конечное сравнение и сколько капитала остается в открытых требованиях",
        "",
        "Пусть $e_t$ и $p_t$ - начисления и выплаты за сессию, "
        "$R_t$ - остаток прав на закрытии, $V_t$ - полная стоимость счета, $T$ - последнее закрытие 30.12.2020. "
        "Из начального $R_0=0$ следует $R_t=R_{t-1}+e_t-p_t$, а средняя дневная доля требований равна "
        "$10\\,000\\sum_{t=1}^T R_t/V_t\\,/\\,T$ в б.п.",
        "",
        "Для суммы $q_i$, начисленной в сессию $a_i$ и выплаченной в сессию $s_i$, "
        "в сумму остатков входят закрытия $a_i\\le t<s_i$. "
        "Для открытого на отсечке права считаем закрытия до $T$ включительно. "
        "Каждую частичную выплату можно считать отдельной строкой с тем же днем начисления",
        "",
        "$$\\sum_{t=1}^T R_t = \\sum_i q_i\\,[\\min(s_i,T+1)-a_i].$$",
        "",
        f"Выплата {usd(first['amount_micro'])} USD в день начисления дает {first['closes_counted']} закрытий. "
        f"Начисление {usd(next_close['amount_micro'])} USD от {next_close['earned']} с выплатой {next_close['paid']} "
        f"дает {next_close['closes_counted']} закрытие, хотя между датами выходные. "
        f"В H последние {usd(late_paid['amount_micro'])} USD, начисленные {late_paid['earned']}, выплачены "
        f"{late_paid['paid']} и учтены на {late_paid['closes_counted']} закрытии. "
        f"В B эта же сумма открыта на {pending['closes_counted']} закрытиях, включая последнее",
        "",
        "| Книга | Начислено, USD | Выплачено, USD | Остаток, USD | Закрытий с правами | Долларо-дни | Средняя доля, б.п. |",
        "|---|---:|---:|---:|---:|---:|---:|",
        *book_rows,
        "",
        "Долларо-день здесь означает 1 USD открытого права на одном закрытии. "
        "Начальная оценка в знаменатель средней дневной доли не входит",
        "",
        "Если $A=\\sum_t e_t$, $P=\\sum_t p_t$, а $K$ объединяет остальные составляющие стоимости на отсечке, "
        "то оценка по начислению равна $K+A$, а оценка только по выплатам равна $K+P$. "
        "Их разность $A-P=R_T$ следует из начального нуля и движения остатка. "
        "Если $D$ - разность конечных стоимостей двух книг при начислении, а $r$ - разность их остатков прав, "
        "то при учете только выплат разность равна $D-r$. Строгая смена порядка требует $D(D-r)<0$. "
        "Иными словами, $D$ должен лежать строго между $0$ и $r$. На границах одно из сравнений дает ничью",
        "",
        f"База для перевода разности в б.п. - начальные {usd(result['start_micro'], 0)} USD каждой книги",
        "",
        "| Пара | При начислении, USD | б.п. | Только выплаты, USD | б.п. | Разница оценок разрыва, USD | б.п. |",
        "|---|---:|---:|---:|---:|---:|---:|",
        *pair_rows,
        "",
        "B и H начисляют одинаковые суммы на одних датах, но сроки последней выплаты различаются. "
        "У B и M совпадают выплаченные к отсечке суммы и даты, но B начисляет дополнительное право. "
        "В обоих примерах учет только выплат переворачивает порядок",
        "",
        "При полной записи начислений и движений до отсечки нижняя граница взвешенного по сумме ожидания "
        "равна наблюдаемым долларо-дням, деленным на всю начисленную сумму. Она достигается, если открытые права "
        "выплачены на первой следующей сессии. Для погашенных частей длительность известна. "
        "Для открытых частей без подтвержденной предельной даты конечной верхней границы нет",
        "",
        f"В B среднее только по выплаченным частям равно {number(waits['paid_only_mean_sessions'], 3)} сессии "
        f"при нижней границе {number(waits['mean_wait_lower_sessions'])} сессии для всей суммы. "
        f"Если оставшиеся {usd(future['amount_micro'])} USD условно выплачены "
        f"на {future['sessions_after_last']}-й сессии после отсечки, "
        f"ожидание этой части составляет {future['wait_sessions_if_paid']} сессии, "
        f"а среднее по всем частям - {number(future['mean_wait_sessions_if_paid'])} сессии. "
        "Этот сценарий задает верхнюю границу лишь при подтвержденном сроке не позднее этой сессии",
        "",
        "Если денежная запись за некоторые даты отсутствует, отсутствие записи само по себе не подтверждает "
        "открытое право, поэтому границу по полному остатку применять нельзя. "
        "При известной полной сумме начислений без такой сверки можно взять сумму долларо-дней только "
        "по выплатам, связанным с датами начисления, и разделить ее на все начисления, "
        "используя нулевой нижний предел для неизвестных сроков. "
        "При отсутствии начислений средняя длительность не определена",
        "",
        "Для вывода о расходуемости нужны подтверждение зачисления на конкретном счете, время и часовой пояс, "
        "свободный остаток перед подачей и ограничения брокера на использование поступлений. "
        "Этот расчет использует условные выплаты и фиксированные остальные составляющие стоимости. "
        "Поведение заявок при другой кассе и годовые рыночные исходы остаются UNKNOWN, допуск NOT_GRANTED",
        "",
    ])


def write_json(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    calendar, cases, versions = read_inputs(args.root)
    requests, results = calculate(calendar, cases)
    args.output.mkdir(parents=True, exist_ok=False)
    write_json(args.output / "input_versions.json", versions)
    write_json(args.output / "results.json", results)
    write_json(args.output / "example.json", {
        "request": requests["B"], "response": results["books"]["B"]["claims"],
    })
    write_json(args.output / "errors.json", error_examples(requests["B"]))
    (args.output / "section.md").write_text(section(results), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
