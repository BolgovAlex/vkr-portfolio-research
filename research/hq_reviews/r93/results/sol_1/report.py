"""Денежные таблицы, свидетельства и раздел рукописи по R93 Sol 1"""

from fractions import Fraction

import decision
from experiments import CENT_MICRO, FEE_PER_CENT, Case, refusal_examples
from r93_sol1_inputs import MANIFEST_SHA256, REVISION


USD_MICRO = 1_000_000
CASES_EXPECTED = 4
PHASE = "R92_FOUR_CAPS"
BASE = ("year", "signal", "phase")
CASH_FIELDS = ("buy_signal_micro", "buy_limit_micro", "buy_limit_premium_micro", "buy_fee_micro",
               "buy_reserve_micro", "cash_margin_micro")


def key(case: Case) -> tuple:
    return case.request["year"], case.request["signal"], decision.FIRST if case.first else PHASE


def order_map(case: Case) -> dict:
    return {row["security_id"]: row for row in case.packet["orders"]}


def money_to_text(micro) -> str:
    return number(Fraction(micro) / USD_MICRO, 6, grouped=True)


def number(value, places: int = 12, *, grouped=False) -> str:
    ticks = round(Fraction(value) * 10**places)
    whole, part = divmod(abs(ticks), 10**places)
    sign = "-" if ticks < 0 else ""
    head = f"{whole:,}".replace(",", " ") if grouped else str(whole)
    return f"{sign}{head},{part:0{places}d}"


def packet_rows(cases: list[Case]):
    for case in cases:
        account = case.request["account"]
        details = "|".join(f'{issue["key"]} - {issue["reason"]}' for issue in case.response.get("issues", []))
        proof = case.answer["proof"]["separate/exact"] if case.verification.get("status") == "OK" else None
        continuous_fee = str((1 - Fraction(proof["capital"])) * account["nav_micro"]) if proof else ""
        packet_ok = case.packet.get("status") == "OK"
        yield (*key(case), case.request["next_session"], case.response["status"], case.stage, details,
               account["nav_micro"], account["cash_micro"], proof["capital"] if proof else "", continuous_fee,
               sum(row["shares"] > 0 for row in case.answer["targets"].values()) if proof else None,
               len(case.packet["orders"]) if packet_ok else None,
               sum(row["required_exit"] for row in case.packet["orders"]) if packet_ok else None,
               *(case.cash.get(name) for name in CASH_FIELDS))


def lot_rows(cases: list[Case]):
    for case in cases:
        if case.verification.get("status") != "OK":
            continue
        account = case.request["account"]
        packet_ok = case.packet.get("status") == "OK"
        orders = order_map(case) if packet_ok else {}
        for representation in decision.CASES:
            proof = case.answer["proof"][representation]
            for sid, position in sorted(proof["positions"].items()):
                held = account["stock"].get(sid, 0)
                target = case.answer["targets"][sid]["shares"]
                mark = case.request["marks_cents"][sid]
                continuous_mark = Fraction(position["lot"]) * mark * CENT_MICRO
                integer_mark = target * mark * CENT_MICRO
                sent = orders.get(sid, {})
                change = sent.get("change", 0) if packet_ok else None
                limit = sent.get("limit_cents")
                quantity = max(change, 0) if change is not None else None
                fee = quantity * (limit or 0) * FEE_PER_CENT if quantity is not None else None
                premium = quantity * ((limit or mark) - mark) * CENT_MICRO if quantity is not None else None
                reserve = quantity * (limit or 0) * CENT_MICRO + fee if quantity is not None else None
                yield (*key(case), representation, sid, held, mark, proof["capital"], position["weight"],
                       position["lot"], target, str(Fraction(integer_mark, account["nav_micro"])),
                       str(continuous_mark - integer_mark), target - held, change, limit, int(sid not in case.request["active"]),
                       premium, fee, reserve)


GAMMA_FIELDS = ("selected", "mark_cents", "shares", "mean", "variance", "weight_at_three", "axis_cap", "gamma_at_cap",
                "capital_at_cap", "gross_min_at_cap", "risky_slack_at_cap", "smallest_covariance_pivot",
                "max_other_residual_security", "max_other_residual", "lot_scale", "lower_open", "upper_closed")


def gamma_rows(cases: list[Case]):
    for case in cases:
        if case.interval.get("status") == "OK":
            for representation in decision.CASES:
                row = case.interval["by_case"][representation]
                yield (*key(case), representation, *(row[field] for field in GAMMA_FIELDS))


def tables(cases: list[Case]):
    return (
        ("packets", (*BASE, "next_session", "status", "stage", "issues", "nav_micro", "cash_micro",
                     "capital_separate_exact", "continuous_fee_micro_exact", "positive_targets", "orders", "required_exits",
                     *CASH_FIELDS), packet_rows(cases)),
        ("lots", (*BASE, "representation", "security_id", "held_shares", "signal_cents", "capital_exact",
                  "continuous_nav_weight_exact", "continuous_shares_exact", "target_shares", "integer_nav_weight_exact",
                  "rounding_loss_micro_exact", "desired_change_shares", "sent_change_shares", "limit_cents",
                  "required_exit", "buy_limit_premium_micro", "buy_fee_micro", "buy_reserve_micro"), lot_rows(cases)),
        ("gamma", (*BASE, "representation", *GAMMA_FIELDS), gamma_rows(cases)),
    )


def summary(cases: list[Case], used: dict, failures: list[dict]) -> tuple[dict, dict]:
    problems = failures + [dict(year=case.request["year"], signal=case.request["signal"], stage=case.stage,
                                status=case.response["status"], issues=case.response["issues"])
                           for case in cases if case.response["status"] != "OK"]
    status = "OK" if not problems and len(cases) == CASES_EXPECTED else "UNKNOWN"
    if any(row["status"] == "STOP" for row in problems):
        status = "STOP"
    probes, starts, packet_facts = {}, {}, []
    for case in cases:
        year, signal, phase = key(case)
        if case.interval.get("status") == "OK":
            starts[year] = {field: value for field, value in case.interval.items() if field != "by_case"}
        if case.packet.get("status") == "OK":
            positive = {sid: value["shares"] for sid, value in case.answer["targets"].items() if value["shares"] > 0}
            packet_facts.append(dict(year=year, signal=signal, phase=phase, positive_targets=positive,
                                     required_exits=sum(row["required_exit"] for row in case.packet["orders"]), **case.cash))
    for year in decision.YEARS:
        first = next((case for case in cases if case.request["year"] == year and case.first
                      and case.verification.get("status") == "OK"), None)
        second = next((case for case in cases if case.request["year"] == year and not case.first), None)
        if first and second:
            probes[year] = refusal_examples(first, second)
    result = dict(status=status, scope="SYNTHETIC_ISOLATED_ONLY", market="STOP", execution="UNKNOWN",
                  annual_result="UNKNOWN", input_revision=REVISION, declared_input_manifest_sha256=MANIFEST_SHA256,
                  inputs=used, expected_signals=CASES_EXPECTED, verified_packets=len(packet_facts), packets=packet_facts,
                  gamma_by_start=starts, refusals=problems,
                  refusal_probes={year: {name: row["status"] for name, row in checks.items()} for year, checks in probes.items()})
    return result, probes


def section(cases: list[Case], result: dict) -> str:
    title = "# Почему на первом сигнале Марковиц остается ниже потолка\n"
    successful = [case for case in cases if case.packet.get("status") == "OK"]
    first = next((case for case in successful if case.interval.get("status") == "OK"), None)
    if first is None:
        return title + "\nНачальный интервал остается неопределенным. Доступные результаты и причины приведены в [сводке](summary.json)\n"
    sid = first.interval["selected"]
    row = first.interval["by_case"]["separate/exact"]
    nav = first.request["account"]["nav_micro"]
    exact = first.answer["proof"]["separate/exact"]
    lot = exact["positions"][sid]
    order = order_map(first)[sid]
    shares = first.interval["shares"]
    mark_micro = shares * row["mark_cents"] * CENT_MICRO
    continuous_fee = (1 - Fraction(exact["capital"])) * nav
    displays = []
    for case in successful:
        year, date, _ = key(case)
        targets = ", ".join(f'{code.split(".")[-1]} = {entry["shares"]}'
                            for code, entry in case.answer["targets"].items() if entry["shares"])
        exits = sum(order["required_exit"] for order in case.packet["orders"])
        displays.append(f'| {year} | {date} | {targets} | {exits} | {money_to_text(case.cash["buy_reserve_micro"])} |')
    display = "\n".join(displays)
    low, high = first.interval["lower_open"], first.interval["upper_closed"]
    method_left = first.interval["lower_cases"][0].split("/", 1)[0]
    method_right = first.interval["upper_cases"][0].split("/", 1)[0]
    starts = result["gamma_by_start"]
    same = len(starts) == 2 and len({(row["lower_open"], row["upper_closed"]) for row in starts.values()}) == 1
    period = "В обоих стартах получены одинаковые точные границы" if same else "Границы ниже относятся к этому старту"
    return title + rf"""
Проверяем, когда положительное среднее дает внутреннюю позицию и при каких условиях ее целое количество сохраняется. Использованы изолированные учебные сигналы США из двух стартов R93. Начальная касса каждой книги M равна 100 000 USD. Счет второй даты взят отдельно из probe с остатками старого состава

## Условие по оси и во всей задаче

Матрицы separate и once содержат по 60 строк с массой $1/60$. При пустом счете и комиссии $f=3/10000$ функция Марковица равна $1+(\mu-f\mathbf{{1}})^\mathsf{{T}}x-\gamma x^\mathsf{{T}}\Sigma x/2$. Для выделенного выпуска $j$ стационарная цель по оси равна $x_j=k/\gamma$, где $k=(\mu_j-f)/\sigma_j^2$. Потолок после комиссии требует $x_j\le 1/(10+f)$. Точное касание возникает при $\gamma_{{cap}}=k(10+f)$

Одномерный корень устанавливает максимум на оси. Для остальных координат проверены производные $\mu_i-f-\Sigma_{{ij}}k$. Они постоянны вдоль внутренней ветви. На заданном входе наибольшая из них равна {number(row["max_other_residual"])} у {row["max_other_residual_security"]}. Для любого другого допустимого вектора скалярное произведение градиента на изменение долей неположительно. Положительные точные пивоты подтверждают положительную определенность ковариации, поэтому квадратичный остаток строго отрицателен для любого ненулевого изменения. Отсюда следует единственность решения во всей задаче

При касании потолка в {row["selected"]} сценарный минимум капитала составляет {number(row["gross_min_at_cap"])} при нижнем пороге $10^{{-9}}$. Запас общего ограничения 80% равен {number(row["risky_slack_at_cap"])} доли исходного NAV. Во всей ветви от касания к меньшей позиции сценарные и общие ограничения проверяются линейностью в $x_j$. При равенстве на потолке производная по выделенной оси нулевая, поэтому тот же критерий подтверждает решение и в точке контакта

## Первый целый лот и касса

На {first.request["signal"]} среднее выделенного выпуска {sid} равно {number(row["mean"])}, дисперсия {number(row["variance"])}. При гамме 3 непрерывная доля составляет {number(Fraction(lot["weight"]) * 100, 8)}% исходного NAV, что соответствует {number(lot["lot"], 8)} акции. После округления вниз остаются {shares} акций или {number(Fraction(mark_micro, nav) * 100, 8)}% NAV. Разница стоимости по сигнальной отметке составляет {money_to_text(Fraction(lot["lot"]) * row["mark_cents"] * CENT_MICRO - mark_micro)} USD

Непрерывная комиссия в задаче составляет {money_to_text(continuous_fee)} USD. Пакет по отметке {row["mark_cents"]} центов имеет сигнальный номинал {money_to_text(first.cash["buy_signal_micro"])} USD. Лимит {order["limit_cents"]} центов добавляет {money_to_text(first.cash["buy_limit_premium_micro"])} USD. Комиссия на лимитный номинал добавляет {money_to_text(first.cash["buy_fee_micro"])} USD. Вместе они дают резерв {money_to_text(first.cash["buy_reserve_micro"])} USD

| Старт | Сигнал | Положительные целые цели, акции | Обязательные выходы | Резерв покупок, USD |
| --- | --- | --- | ---: | ---: |
{display}

В пробах второй даты свидетельство подтверждает четыре положительные цели на потолках, включая новый выпуск. Единственность этого решения на состоянии probe исключает начальную гипотезу об одной положительной цели. Подача первой даты и счет второй даты относятся к самостоятельным пробам

## Граница гаммы

Для каждой интерполяции непрерывное количество равно $K/\gamma$, где $K=kN/P_j$, $N$ - капитал до сделки, $P_j$ - отметка за акцию. Условие $n\le K/\gamma<n+1$ эквивалентно $K/(n+1)<\gamma\le K/n$. Левая граница открыта, потому что она уже дает {shares + 1} акций. Правая замкнута, потому что она еще дает {shares} акций

{period}. Общий интервал для {shares} акций имеет нижнюю границу около {number(low)} и верхнюю около {number(high)}. Нижний конец определяет {method_left}, верхний - {method_right}. Exact и binary64 совпадают при нулевых входящих долях. Касание потолка находится около {number(row["gamma_at_cap"])} для separate. Для обоих способов капитал, ограничения и остаточные производные доказаны на всем интервале. Точные дроби концов, касания и резервов доступны в расчетах

Сравнение относится к вымышленным прогнозам и ценам ZZ. Сигнальные доказательства и резерв покрывают отдельные подачи. Исполнение и годовой результат остаются UNKNOWN, рыночный допуск STOP. [Доли и лоты](lots.csv), [интервалы](gamma.csv), [сводка](summary.json)
"""
