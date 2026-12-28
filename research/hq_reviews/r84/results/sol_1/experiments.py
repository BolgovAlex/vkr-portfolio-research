"""Авторские счета R84 и передача доказанных целей в принятый пакет R83"""

from copy import deepcopy
from fractions import Fraction as F

from decision import REVIEW_DIR, START_NAV, kit, load_pinned, process, verify


packet_adapter = load_pinned(REVIEW_DIR / "r83/results/sol_1/adapter.py",
                             "b9ee70bf2f8c3a0bf6921bcba93d09e8e4cc2f370bf1ce0e8f169b89f850bb73")
CENT_MICRO = 10_000
FEE_BP = 3


def fixture_request(case, signal):
    month = case["signals"][signal]
    active, marks = month["active"], month["marks_cents"]
    if signal == min(case["signals"]):
        stock = {}
    else:
        outside = next(sid for sid in marks if sid not in active)
        stock = {active[0]: 1350, active[1]: 650, active[3]: 225, active[15]: 500, outside: 300}
    equity = sum(held * marks[sid] * CENT_MICRO for sid, held in stock.items())
    account = dict(model="M", date=signal, stock=stock, marks_cents={sid: marks[sid] for sid in stock},
                   nav_micro=START_NAV, cash_micro=START_NAV - equity, rights=[], unsettled=[])
    return kit.decision(case["year"], "M", signal, month, case["template"], account)


def ok(result, description):
    if result["status"] != "OK":
        raise ValueError(f"{description}: {result}")
    return result


def confirmed(request):
    answer = ok(process(request), "решение")
    ok(verify(request, answer), "проверка доказательства")
    return answer


def submit(request, answer):
    ok(verify(request, answer), "доказательство перед подачей")
    packet = {name: request[name] for name in
              ("year", "model", "signal", "date", "synthetic", "active", "account", "marks_cents", "next_session")}
    return ok(packet_adapter.process(dict(packet, op="packet", targets=answer["targets"])), "подача R83")


def covered_states(fixtures):
    rows = []
    for case in fixtures:
        if case["label"] != "SYNTHETIC" or len(case["signals"]) != 12:
            raise ValueError("ожидается вымышленный набор из 12 сигналов")
        for signal in sorted(case["signals"]):
            request = fixture_request(case, signal)
            answer = confirmed(request)
            sample = "empty_initial" if signal == min(case["signals"]) else "independent_mixed_positions"
            rows.append(dict(year=case["year"], signal=signal, sample=sample, active=request["active"],
                             account=request["account"], **answer))
    return rows


def with_receivable(request, *, cash, origin, nav=START_NAV, stock=None):
    """Задать отдельное состояние с начисленным правом и заданной свободной кассой"""
    account = deepcopy(request["account"])
    if stock is not None:
        account["stock"] = stock.copy()
        account["marks_cents"] = {sid: request["marks_cents"][sid] for sid in stock}
    equity = sum(qty * account["marks_cents"][sid] * CENT_MICRO for sid, qty in account["stock"].items())
    claim = nav - cash - equity
    if claim < 0:
        raise ValueError("перенос превышает свободные деньги этого состояния")
    account.update(nav_micro=nav, cash_micro=cash, rights=[], unsettled=[])
    if claim:
        account["rights"].append(dict(security_id=request["active"][5], origin=origin,
                                    planned=request["next_session"], amount_micro=claim))
    return dict(request, account=account)


def ceiling(numerator, denominator):
    return (numerator + denominator - 1) // denominator


def left_boundary(quantities, full_reserve, cash):
    return max(ceiling((qty * cash // full_reserve) * full_reserve, qty) for qty in quantities)


def order_quantities(packet, buys, sales):
    changes = {row["security_id"]: row["change"] for row in packet["orders"]}
    return ({sid: changes.get(sid, 0) for sid in buys}, {sid: changes.get(sid, 0) for sid in sales})


def cash_experiment(case):
    initial, signal, *_ = sorted(case["signals"])
    origin = case["signals"][initial]["next_session"]
    request = fixture_request(case, signal)
    answer = ok(process(request), "решение для кассовой проверки")
    full_packet = submit(request, answer)
    buy_rows = [row for row in full_packet["orders"] if row["change"] > 0]
    buys = {row["security_id"]: row["change"] for row in buy_rows}
    sales = {row["security_id"]: row["change"] for row in full_packet["orders"] if row["change"] < 0}
    base_mark = sum(qty * request["marks_cents"][sid] * CENT_MICRO for sid, qty in buys.items())
    limit_nominal = sum(row["change"] * row["limit_cents"] * CENT_MICRO for row in buy_rows)
    fee = sum(row["change"] * row["limit_cents"] * FEE_BP for row in buy_rows)
    full = limit_nominal + fee
    if full != full_packet["reserve_micro"] or full > request["account"]["cash_micro"]:
        raise ValueError("полный пакет не совпал с независимой суммой")
    lower = left_boundary(buys.values(), full, full - 1)
    lower_second = left_boundary(buys.values(), full, lower - 1)
    variants = [
        ("lower_second_start", lower_second), ("below_lower", lower - 1),
        ("lower_start", lower), ("above_lower", lower + 1),
        ("below_full", full - 1), ("full", full), ("above_full", full + 1),
    ]
    rows = []
    for name, cash in variants:
        adjusted = with_receivable(request, cash=cash, origin=origin)
        amended = ok(process(adjusted), "решение после переноса в требования")
        packet = submit(adjusted, amended)
        if amended["targets"] != answer["targets"] or amended["proof"] != answer["proof"]:
            raise ValueError("переход между деньгами и правом изменил математическое решение")
        actual_buys, actual_sales = order_quantities(packet, buys, sales)
        factor = min(F(cash, full), 1)
        expected = {sid: qty * factor.numerator // factor.denominator for sid, qty in buys.items()}
        expected_reserve = sum(expected[row["security_id"]] * row["limit_cents"] * (CENT_MICRO + FEE_BP)
                               for row in buy_rows)
        if (actual_buys, actual_sales, packet["reserve_micro"]) != (expected, sales, expected_reserve):
            raise ValueError("кассовая отсечка R83 расходится с точной формулой")
        claim = adjusted["account"]["rights"][0]["amount_micro"]
        rows.append(dict(case=name, cash_micro=cash, rights_micro=claim, nav_micro=adjusted["account"]["nav_micro"],
                         request_sha256=amended["request_sha256"],
                         buy_shares=sum(actual_buys.values()), sell_shares=-sum(actual_sales.values()),
                         **dict(zip(("buy_1", "buy_2", "buy_3"), actual_buys.values(), strict=True)),
                         reserve_micro=packet["reserve_micro"]))
    packet_top = dict(buys=buys, sales=sales, forced=[row["security_id"] for row in full_packet["orders"] if row["required_exit"]])
    intervals = []
    for left, right in ((lower_second, lower - 1), (lower, full - 1), (full, request["account"]["cash_micro"])):
        factor = min(F(left, full), 1)
        counts = [qty * factor.numerator // factor.denominator for qty in buys.values()]
        intervals.append(dict(low_micro=left, high_micro=right, buy_1=counts[0], buy_2=counts[1], buy_3=counts[2],
                              sell_shares=-sum(sales.values()), reserve_micro=sum(
                                  qty * row["limit_cents"] * (CENT_MICRO + FEE_BP)
                                  for qty, row in zip(counts, buy_rows, strict=True))))
    metadata = dict(year=case["year"], signal=signal, receipt_origin=origin, receipt_planned=request["next_session"],
                    packet=packet_top, limit_by_buy={row["security_id"]: row["limit_cents"] for row in buy_rows},
                    mark_nominal_micro=base_mark, limit_extra_micro=limit_nominal - base_mark, fee_micro=fee,
                    full_reserve_micro=full, near_lower_boundary_micro=lower,
                    cash_anchor_micro=request["account"]["cash_micro"])
    return rows, intervals, metadata


def different_targets_same_packet(case):
    initial, signal, *_ = sorted(case["signals"])
    origin = case["signals"][initial]["next_session"]
    baseline = fixture_request(case, signal)
    old = next(sid for sid in baseline["account"]["stock"] if sid not in baseline["active"])
    results = []
    for nav in (START_NAV, START_NAV + 100_000_000):
        request = with_receivable(baseline, cash=100_000_000, origin=origin, nav=nav, stock={old: 300})
        answer = ok(process(request), "решение для сравнения подач")
        bought = {sid: target["shares"] for sid, target in answer["targets"].items() if target["shares"] > 0}
        results.append(dict(account=request["account"], bought_targets=bought, packet=submit(request, answer)))
    if results[0]["bought_targets"] == results[1]["bought_targets"] or results[0]["packet"] != results[1]["packet"]:
        raise ValueError("контроль одинаковой подачи при разных целях не воспроизвелся")
    return results


def refusal_experiment(case):
    initial, signal, following, *_ = sorted(case["signals"])
    origin = case["signals"][initial]["next_session"]
    request = fixture_request(case, signal)
    answer = confirmed(request)
    saved = []

    def store(name, result, status):
        if result["status"] != status:
            raise ValueError(f"{name}: ожидался {status}, получен {result}")
        saved.append(dict(case=name, response=result))

    altered = deepcopy(answer)
    altered["proof"]["separate/exact"]["capital"] = "1"
    store("changed_capital_same_targets", verify(request, altered), "STOP")

    different = with_receivable(request, cash=request["account"]["cash_micro"] - 1, origin=origin)
    store("proof_carried_to_another_account", verify(different, answer), "STOP")

    moved = fixture_request(case, following)
    store("proof_carried_to_another_signal", verify(moved, answer), "STOP")

    altered = deepcopy(answer)
    del altered["proof"]["once/binary64"]
    store("one_proof_missing", verify(request, altered), "UNKNOWN")

    sale = deepcopy(request)
    sale["account"]["nav_micro"] += 1
    store("contradictory_nav", process(sale), "STOP")
    store("missing_answer", verify(request, None), "UNKNOWN")

    cap_names = [request["active"][i] for i in (0, 1, 2, 15)]
    integer_edge = with_receivable(request, cash=60_000_000_000, origin=origin,
                                   stock=dict.fromkeys(cap_names, 1000))
    store("whole_share_disagreement_at_cap", process(integer_edge), "UNKNOWN")
    return saved
