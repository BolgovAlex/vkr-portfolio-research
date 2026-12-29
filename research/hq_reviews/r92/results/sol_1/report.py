"""Таблицы учебной атрибуции стоимости и границы кассы"""

from fractions import Fraction

from analysis_cash import (BP, CENT_MICRO, FEE_PER_CENT, USD_MICRO, CashCosts, Measurements, Order,
                           cash_boundary, reserve)
from experiments import Case
from r92_sol1_inputs import MANIFEST_HASH, REVISION


DISPLAY = 1_000_000_000
KEY = ("year", "signal")
COST_FIELDS = ("at_signal_micro", "at_limit_micro", "premium_micro", "fees_micro", "reserve_micro",
               "cent_floor_saving_micro_exact", "premium_bp_at_signal", "fee_bp_at_limit", "extra_reserve_bp_at_signal")
CASE_BASE = (*KEY, "next_session", "status", "stage", "issues", "nav_micro", "cash_micro")
CASE_METRICS = ("required_exits", "desired_buy_orders", "sent_buy_orders", "continuous_mark_micro_exact",
                "integer_mark_micro", "rounding_loss_micro_exact", "rounding_loss_bp_of_continuous",
                "rounding_loss_bp_of_nav", "cash_after_reserve_micro")


def exact(value: Fraction | int | None) -> str:
    return "" if value is None else str(value)


def decimal(value: Fraction | int | None) -> str:
    if value is None:
        return ""
    ticks = round(Fraction(value) * DISPLAY)
    whole, rest = divmod(abs(ticks), DISPLAY)
    return f"{'-' if ticks < 0 else ''}{whole}.{rest:09d}"


def usd(value: Fraction | int) -> str:
    whole, part = decimal(Fraction(value) / USD_MICRO).split(".")
    sign = "-" if whole.startswith("-") else ""
    return sign + f"{abs(int(whole)):,}".replace(",", " ") + "," + part


def bps(numerator: Fraction | int, denominator: Fraction | int) -> Fraction | None:
    return Fraction(BP * numerator, denominator) if denominator else None


def cost_values(cost: CashCosts) -> tuple:
    return (cost.at_signal_micro, cost.at_limit_micro, cost.premium_micro, cost.fees_micro, cost.reserve_micro,
            exact(cost.saved_by_cent_floor_micro), decimal(bps(cost.premium_micro, cost.at_signal_micro)),
            decimal(bps(cost.fees_micro, cost.at_limit_micro)),
            decimal(bps(cost.reserve_micro - cost.at_signal_micro, cost.at_signal_micro)))


def year_signal(case: Case) -> tuple[str, str]:
    return case.request["year"], case.request["signal"]


def issues(case: Case) -> list:
    answer = {"decision": case.answer, "verify": case.verification, "packet": case.packet}[case.stage]
    return answer.get("issues", [])


def case_rows(cases: list[Case]):
    for case in cases:
        account = case.request["account"]
        details = "|".join(f'{issue["key"]} - {issue["reason"]}' for issue in issues(case))
        base = (*year_signal(case), case.request["next_session"], case.status, case.stage, details,
                account["nav_micro"], account["cash_micro"])
        m = case.measurements
        if m is None:
            yield (*base, *[""] * (len(CASE_METRICS) + 2 * len(COST_FIELDS)))
            continue
        yield (*base, sum(order.required_exit for order in m.sent), sum(order.change > 0 for order in m.desired),
               sum(order.change > 0 for order in m.sent), exact(m.ideal_micro),
               sum(lot.target * lot.mark * CENT_MICRO for lot in m.lots), exact(m.rounding_loss_micro),
               decimal(bps(m.rounding_loss_micro, m.ideal_micro)), decimal(bps(m.rounding_loss_micro, account["nav_micro"])),
               account["cash_micro"] - m.sent_costs.reserve_micro, *cost_values(m.desired_costs), *cost_values(m.sent_costs))


def boundary_buy_vectors(measurements: Measurements) -> dict[int, dict[str, Order]]:
    return {cash: {row.security_id: row for row in orders} for cash, orders in cash_boundary(measurements.desired)}


def change(orders: dict[str, Order], sid: str) -> int:
    return orders[sid].change if sid in orders else 0


def lot_rows(cases: list[Case]):
    for case in cases:
        m = case.measurements
        if m is None:
            continue
        variants = boundary_buy_vectors(m)
        full = m.desired_costs.reserve_micro
        for lot in sorted(m.lots, key=lambda row: row.security_id):
            sent, desired = lot.sent, lot.desired
            qty = max(sent.change, 0) if sent is not None else 0
            limit = sent.limit_cents if sent is not None else None
            premium = qty * (limit - lot.mark) * CENT_MICRO if limit is not None else 0
            fee = qty * limit * FEE_PER_CENT if limit is not None else 0
            cells = [Fraction(item["positions"][lot.security_id]["lot"]) for item in case.answer["proof"].values()]
            yield (*year_signal(case), lot.security_id, lot.held, lot.mark, exact(lot.continuous), lot.target,
                   exact(min(cells)), exact(max(cells)), exact(lot.rounding_loss_micro),
                   desired.change if desired is not None else 0,
                   desired.limit_cents if desired is not None else None, sent.change if sent is not None else 0,
                   limit, int(desired.required_exit) if desired is not None else 0, qty * lot.mark * CENT_MICRO,
                   premium, fee, sent.buy_reserve if sent is not None else 0, change(variants[full], lot.security_id),
                   change(variants[full - 1], lot.security_id) if full else None)


def boundary_rows(cases: list[Case]):
    for case in cases:
        m = case.measurements
        if m is None:
            continue
        desired = {order.security_id: order for order in m.desired}
        for i, (cash, received) in enumerate(cash_boundary(m.desired)):
            sent = {order.security_id: order for order in received}
            qty = sum(change(sent, sid) != row.change for sid, row in desired.items() if row.change > 0)
            exits_ok = all(change(sent, sid) == row.change for sid, row in desired.items() if row.change < 0)
            yield (*year_signal(case), "AT_RESERVE" if i == 0 else "ONE_MICRO_BELOW", cash,
                   m.desired_costs.reserve_micro, reserve(received), cash - reserve(received),
                   qty, int(exits_ok), "FROZEN_ORDERS_ONLY")


def all_tables(cases: list[Case]):
    return (
        ("packets", (*CASE_BASE, *CASE_METRICS, *(f"desired_{f}" for f in COST_FIELDS), *(f"sent_{f}" for f in COST_FIELDS)),
         case_rows(cases)),
        ("lots", (*KEY, "security_id", "held", "signal_cents", "continuous_shares_exact", "target_shares",
                  "min_continuous_four_exact", "max_continuous_four_exact", "rounding_loss_micro_exact", "desired_change",
                  "desired_limit_cents", "sent_change", "sent_limit_cents", "required_exit", "buy_at_signal_micro",
                  "limit_premium_micro", "buy_fee_micro", "reserve_micro", "change_at_full_reserve",
                  "change_one_micro_below"), lot_rows(cases)),
        ("cash_boundary", (*KEY, "probe", "cash_micro", "full_reserve_micro", "received_reserve_micro", "remaining_micro",
                           "buys_changed", "sales_unchanged", "scope"), boundary_rows(cases)),
    )


def extrema(examples: list[Case], measure_value) -> dict:
    rows = [(value, *year_signal(case)) for case in examples if (value := measure_value(case)) is not None]
    if not rows:
        return {}
    low, high = min(rows, key=lambda row: row[0]), max(rows, key=lambda row: row[0])
    return {name: dict(value_exact=exact(value), value=decimal(value), year=year, signal=signal)
            for name, (value, year, signal) in (("min", low), ("max", high))}


def measurement(case: Case) -> Measurements:
    result = case.measurements
    if result is None:
        raise ValueError("нет подтвержденной подачи")
    return result


def summary(cases: list[Case], used: dict[str, str], refusals: dict, early: list[dict] | None = None) -> dict:
    usable = [case for case in cases if case.measurements is not None]
    missing = [{"year": year_signal(case)[0], "signal": year_signal(case)[1], "status": case.status,
                "stage": case.stage, "issues": issues(case)} for case in cases if case.status != "OK"]
    missing.extend(early or [])
    statuses = {row["status"] for row in missing}
    complete_grid = len(cases) == len(usable) == 24 and not missing
    status = "STOP" if "STOP" in statuses else "OK" if complete_grid else "UNKNOWN"
    within_limit = sum(measurement(case).desired == measurement(case).sent for case in usable)
    boundary = list(boundary_rows(usable))
    changed = sum(row[6] > 0 for row in boundary if row[2] == "ONE_MICRO_BELOW")
    return dict(status=status, scope="SYNTHETIC_ISOLATED_ONLY", market_use="STOP", input_revision=REVISION,
                declared_input_manifest_sha256=MANIFEST_HASH, inputs=used, expected_signals=24, verified_packets=len(usable),
                verified_by_year={year: sum(case.request["year"] == year for case in usable) for year in ("2019", "2021")},
                required_exits=sum(order.required_exit for case in usable for order in measurement(case).sent),
                full_isolated_packets=within_limit, isolated_cash_cut_packets=len(usable) - within_limit,
                isolated_boundary_probes=len(boundary), one_micro_below_changes=changed,
                refusals=missing, author_probes={name: row.get("status", "UNKNOWN") for name, row in refusals.items()},
                extrema=dict(
                    rounding_loss_micro=extrema(usable, lambda c: measurement(c).rounding_loss_micro),
                    rounding_bp_of_continuous=extrema(usable, lambda c: bps(measurement(c).rounding_loss_micro,
                                                                            measurement(c).ideal_micro)),
                    rounding_bp_of_nav=extrema(usable, lambda c: bps(measurement(c).rounding_loss_micro,
                                                                    c.request["account"]["nav_micro"])),
                    limit_premium_micro=extrema(usable, lambda c: measurement(c).sent_costs.premium_micro),
                    limit_premium_bp_of_signal_buy=extrema(usable, lambda c: bps(measurement(c).sent_costs.premium_micro,
                                                                                measurement(c).sent_costs.at_signal_micro)),
                    fees_micro=extrema(usable, lambda c: measurement(c).sent_costs.fees_micro),
                    extra_reserve_micro=extrema(usable, lambda c: measurement(c).sent_costs.reserve_micro
                                                                 - measurement(c).sent_costs.at_signal_micro),
                    extra_reserve_bp_of_signal_buy=extrema(usable, lambda c: bps(measurement(c).sent_costs.reserve_micro
                                                                                - measurement(c).sent_costs.at_signal_micro,
                                                                                measurement(c).sent_costs.at_signal_micro)),
                    spare_cash_micro=extrema(usable, lambda c: c.request["account"]["cash_micro"]
                                                                   - measurement(c).sent_costs.reserve_micro),
                    cell_margin_shares=extrema(usable, active_cell_margin),
                ))


def active_cell_margin(case: Case) -> Fraction | None:
    distances = []
    for representation in case.answer["proof"].values():
        for position in representation["positions"].values():
            if position["floor"] > 0:
                delta = Fraction(position["lot"]) - position["floor"]
                distances.append(min(delta, 1 - delta))
    return min(distances, default=None)


def section(cases: list[Case], result: dict) -> str:
    usable = [case for case in cases if case.measurements is not None]
    if not usable:
        return ("# Целые цели Марковица и кассовая граница\n\n"
                "Для этой выдачи отсутствует подтвержденная учебная подача. "
                "Основания STOP и UNKNOWN сохранены в [сводке](summary.json)\n")
    sample = next((case for case in usable if year_signal(case) == ("2019", "2019-01-31")), usable[0])
    m = measurement(sample)
    cash, nav = sample.request["account"]["cash_micro"], sample.request["account"]["nav_micro"]
    full = m.desired_costs.reserve_micro
    bounds = cash_boundary(m.desired)
    extrema_values = result["extrema"]
    items = []
    for label, key, formatter in (
        ("Потеря при переходе к целым целям, USD", "rounding_loss_micro", usd),
        ("Потеря, б.п. от непрерывной стоимости целей", "rounding_bp_of_continuous", ru),
        ("Потеря, б.п. от NAV сигнала", "rounding_bp_of_nav", ru),
        ("Надбавка лимита к сигнальному номиналу покупки, USD", "limit_premium_micro", usd),
        ("Надбавка лимита, б.п. от сигнального номинала покупки", "limit_premium_bp_of_signal_buy", ru),
        ("Комиссия на лимитный номинал покупки, USD", "fees_micro", usd),
        ("Добавочный резерв к сигнальному номиналу покупки, USD", "extra_reserve_micro", usd),
        ("Добавочный резерв, б.п. от сигнального номинала покупки", "extra_reserve_bp_of_signal_buy", ru),
    ):
        row = extrema_values[key]
        if not row:
            items.append(f"| {label} | UNKNOWN | UNKNOWN |")
            continue
        lo, hi = (row[k] for k in ("min", "max"))
        items.append(f'| {label} | {formatter(Fraction(lo["value_exact"]))} ({lo["signal"]}) | '
                     f'{formatter(Fraction(hi["value_exact"]))} ({hi["signal"]}) |')
    table = "\n".join(items)
    orders = []
    for lot in m.lots:
        if lot.sent is not None and (lot.sent.required_exit or lot.sent.change > 0):
            orders.append(f"| {lot.security_id} | {lot.held} | {lot.target} | {lot.sent.change} | "
                          f"{lot.mark} | {lot.sent.limit_cents} | {usd(lot.sent.buy_reserve)} |")
    example = "\n".join(orders)
    observed_markup = m.sent_costs.premium_micro
    observed_fee = m.sent_costs.fees_micro
    costs = f"Из резерва {usd(m.sent_costs.reserve_micro)} USD {usd(m.sent_costs.at_signal_micro)} USD "
    costs += f"приходятся на покупки по отметке, {usd(observed_markup)} USD на надбавку лимита и {usd(observed_fee)} USD на комиссию"
    if len(bounds) == 2:
        _, low_orders = bounds[1]
        high, low = ({order.security_id: order.change for order in sequence if order.change > 0}
                     for sequence in (bounds[0][1], low_orders))
        cash_text = (f"При кассе {usd(full)} USD отправляются полные покупки "
                     f"{', '.join(str(value) for value in high.values())}. При {usd(full - 1)} USD подаются "
                     f"{', '.join(str(low.get(sid, 0)) for sid in high)}, резерв равен {usd(reserve(low_orders))} USD. "
                     f"Разница резервов {usd(full - reserve(low_orders))} USD")
    else:
        cash_text = "У этого сигнала нет положительного резерва покупок, поэтому нижняя соседняя касса недопустима"
    return f"""# Как цены меняют целую цель и кассовый резерв

Проверены независимые состояния Марковица M в двух учебных календарях США за 2019 и 2021 годы. Использовано {result["verified_packets"]} состояний при ценах ZZ из R92. В каждом примере капитал до решения равен {usd(nav)} USD. Первое решение каждого старта получает пустой счет. Остальные получают отдельно заданные остатки предыдущего состава. Каждый пример начинается со своего счета

## От непрерывной цели к целым акциям

Для старого состава доля $c_i=q_i P_i/N$ использует текущую отметку $P_i$ и собственный NAV $N$. На заданной учебной грани четыре выпуска имеют целевые доли $A/10$. У остальных выпусков, включая выбывшие, цели нулевые. Капитал после непрерывной комиссии удовлетворяет $A=1-f[e+\\sum_i |x_i-c_i|]$, где сумма берется по действующему составу, $e$ - исходная доля выбывших, а $f=3/10000$. После переноса влево выражение строго возрастает по единственной переменной $A/10$. Знак в каждой точке излома задает сторону абсолютного значения, после чего решение выражается одной линейной формулой

Верификатор повторно проверяет матрицы, положительные пивоты ковариации, дополняющую нежесткость, стационарность, допустимость и точную целую ячейку. Строгая вогнутость квадратичной части фиксирует решение задачи на учебном входе. У всех четырех свидетельств, separate и once на точных долях и на долях после перевода через binary64, должна совпасть целая цель. При расхождении целых цель имеет статус UNKNOWN

Денежная потеря округления по выпуску равна $P_i(q_i^*-\\lfloor q_i^*\\rfloor)$, где $P_i$ в USD на акцию, $q_i^*$ - непрерывная цель из separate/exact. Покупки считаются по разности целой цели и имеющегося количества. Для каждой покупки резерв равен целому лимиту, умноженному на количество и на $1+f$. Добавочный резерв к сигнальному номиналу состоит из надбавки лимита и комиссии 3 б.п. на лимитный номинал. Источник финансирования подачи - доступная касса на сигнале

| Показатель | Минимум | Максимум |
| --- | ---: | ---: |
{table}

## Граница на сигнале {sample.request["signal"]}

При свободной кассе {usd(cash)} USD и NAV {usd(nav)} USD получаем следующие покупки и обязательный выход. Остальные продажи приведены в [таблице по выпускам](lots.csv)

| Выпуск | Остаток, шт. | Цель, шт. | Подача, шт. | Сигнал, центы | Лимит, центы | Резерв, USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{example}

{costs}. Округление покупочных лимитов вниз до цента уменьшило резерв на {usd(m.sent_costs.saved_by_cent_floor_micro)} USD относительно неокругленного предела в 105% отметки. Потеря стоимости при переводе непрерывных целей в целые равна {usd(m.rounding_loss_micro)} USD

Отдельная арифметическая проба использует фиксированные заявки и лимиты. При доступной кассе $C$ ниже резерва $R$ отправляемая покупка $Q_i$ равна $\\lfloor Q_i^* C/R\\rfloor$, где $Q_i^*$ - целая заявка до отсечки. В расчете $C=R-1$ в микро-USD, причем $0<Q_i^*/R<1$ для каждой покупки. Поэтому каждая покупка уменьшается ровно на одну акцию, а продажи сохраняют объем. {cash_text}. В {result["full_isolated_packets"]} из {result["verified_packets"]} подтвержденных исходных проб свободная касса позволила подать полный пакет

Проверки относятся к одной заранее заданной учебной грани и изолированным состояниям. Исполнение, рыночное проскальзывание и годовой результат остаются UNKNOWN. Рыночный допуск STOP. [Кассовые пробы](cash_boundary.csv), [сводка](summary.json)
"""


def ru(value: Fraction | int) -> str:
    return decimal(value).replace(".", ",")
