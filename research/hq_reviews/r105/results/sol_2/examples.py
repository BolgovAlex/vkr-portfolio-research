"""Изолированные учебные переходы по заданным целям и ответам."""

TARGETS = {
    "start": {"T000": 40, "T002": 5, "T004": 10},
    "exit": {"T002": 5, "T004": 10, "T005": 3},
    "retry": {"T004": 10, "T005": 3, "T006": 4},
    "wrap_before": {"T598": 9, "T599": 6, "T000": 7, "T002": 4},
    "wrap_after": {"T000": 7, "T001": 3, "T002": 4},
    "exposure": {"T000": 1425, "T001": 1302, "T002": 1199, "T003": 1111,
                 "T004": 1035, "T005": 968, "T006": 910, "T007": 858},
    "priority": {"T002": 3, "T004": 2},
}

# Пакеты зафиксированы до чтения последующей цены
ORDERS = {
    "start": {"T002": (5, 832), "T004": (2, 964)},
    "exit": {"T000": (-40, 719), "T005": (3, 1050)},
    "after_sale": {"T002": (-5, 870), "T006": (4, 1135)},
    "retry": {"T000": (-40, 738), "T002": (-5, 870), "T006": (4, 1135)},
    "wrap_before": {"T002": (4, 905)},
    "wrap_after": {"T001": (3, 858), "T598": (-9, 7042), "T599": (-6, 7108)},
    "exposure": {"T000": (1425, 700), "T001": (1302, 766), "T002": (1199, 832), "T003": (1111, 898),
                 "T004": (1035, 964), "T005": (968, 1031), "T006": (910, 1097), "T007": (858, 1163)},
    "priority": {"T000": (-40, 719), "T002": (2, 851)},
}

# Доступная касса, непогашенные требования и резерв по программе примера
PLANS = {
    "start": (99_642_880_000, {}, 60_898_264),
    "exit": (99_582_001_742, {"000/D/T000": 2_000_000}, 31_509_450),
    "after_sale": (99_840_006_012, {"001/D/T002": 350_000}, 45_413_620),
    "retry": (99_552_492_292, {"001/D/T002": 350_000}, 45_413_620),
    "wrap_before": (98_887_430_000, {}, 36_210_860),
    "wrap_after": (98_851_259_152, {"299/D/T598": 810_000}, 25_747_722),
    "exposure": (100_000_000_000, {}, 79_843_445_850),
    "priority": (17_100_000, {}, 17_025_106),
}

# Исполненные количества, списание, продажи, комиссия и новые требования
POSTS = {
    "start": ({"T002": 5, "T004": 2}, 60_878_258, {}, 18_258, {"000/D/T000": 2_000_000}),
    "exit": ({"T000": -40, "T005": 3}, 31_509_450, {"T000": 287_513_720}, 95_730,
             {"001/D/T002": 350_000, "001/S/T000": 287_513_720}),
    "refusal": ({"T005": 3}, 31_509_450, {}, 9_450, {"001/D/T002": 350_000}),
    "after_sale": ({"T002": -5, "T006": 4}, 45_333_596, {"T002": 43_486_950}, 26_646,
                   {"002/D/T004": 900_000, "002/S/T002": 43_486_950}),
    "retry": ({"T000": -40, "T002": -5, "T006": 4}, 45_333_596,
              {"T000": 295_511_320, "T002": 43_486_950}, 115_326,
              {"002/D/T004": 900_000, "002/S/T000": 295_511_320, "002/S/T002": 43_486_950}),
    "wrap_before": ({"T002": 4}, 36_170_848, {}, 10_848, {"299/D/T598": 810_000}),
    "wrap_after": ({"T598": -9}, 0, {"T598": 634_579_569}, 190_431,
                   {"300/D/T000": 350_000, "300/S/T598": 634_579_569}),
    "exposure": (TARGETS["exposure"], 79_816_077_642, {}, 23_937_642, {}),
}


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def separately_funded(signal, holdings, nav=100_000_000_000):
    marks = {issue: signal["marks"][issue] for issue in holdings}
    value = sum(holdings[issue] * marks[issue] * 10_000 for issue in holdings)
    return dict(step=signal["step"] - 1, cash=nav - value, old=dict(holdings), marks=marks, claims={})


def demo_plan(account, state, signal, case, substitute=None):
    old, marks = state["old"], signal["marks"]
    opening, pending, reserve = PLANS[case]
    mode = "EVEN"
    selected = signal["h"]
    goal_key = "retry" if case == "after_sale" else case
    wanted = {issue: TARGETS[goal_key].get(issue, 0) for issue in selected}
    package = dict(orders=dict(ORDERS[case]), reserve=reserve) if substitute is None else substitute
    trace = []

    def release(step, cash, claims, schedule):
        check((step, cash, claims, schedule) == (signal["step"], state["cash"], state["claims"], mode),
              "Аргументы учебного погашения")
        trace.append("release")
        return opening, dict(pending)

    def target(nav, held, signal_marks, chosen):
        check(nav == account.exposure(state)["nav"], "Цель получает стоимость того же входящего счета")
        check((held, signal_marks, chosen) == (old, marks, selected), "Аргументы учебной цели")
        trace.append("target")
        return dict(wanted)

    def prepare(held, goals, cash, signal_marks):
        check((held, goals, cash, signal_marks) == (old, wanted, opening, marks), "Аргументы учебной подачи")
        trace.append("prepare")
        return package

    ticket = account.plan(state, signal, "H", mode, target, release, prepare)
    return ticket, trace


def demo_post(account, before, plan, later, key, response):
    ticket, planned_trace = plan
    trace = list(planned_trace)

    def unexpected(*args):
        raise AssertionError("После неизвестной цены учет не должен начинаться")

    error = None
    if response is None:
        state, detail = None, None
        error = capture(lambda: account.post(ticket, later, unexpected, unexpected), "UNKNOWN")
    else:
        fills, paid, sales, fee, earned_claims = POSTS[response]

        def settle(package, prices):
            check(package == ticket["package"] and prices == later["prices"], "Аргументы учебного исполнения")
            trace.append("settle")
            return dict(filled=dict(fills), paid=paid, sales=dict(sales), fee=fee)

        def accrue(step, held, units, net_sales):
            check((step, held, units, net_sales) == (ticket["step"], before["old"], later["units"], sales),
                  "Аргументы учебного начисления")
            trace.append("accrue")
            return dict(earned_claims)

        state, detail = account.post(ticket, later, settle, accrue)
    return dict(case=key, before=before, ticket=ticket, later=later, state=state,
                detail=detail, error=error, calls=trace)


def capture(function, status):
    try:
        function()
    except ValueError as error:
        if str(error).startswith(status + " "):
            return str(error)
        raise
    raise AssertionError(f"Ожидался статус {status}")


def edited(later, field, issue, value):
    return {**later, field: {**later[field], issue: value}}


def first_steps(account, fixture):
    sig0 = fixture.signal(0)
    before0 = separately_funded(sig0, {"T000": 40, "T004": 8})
    plan0 = demo_plan(account, before0, sig0, "start")
    start = demo_post(account, before0, plan0, fixture.outcome(0), "start", "start")

    sig1 = fixture.signal(1)
    before1 = start["state"]
    plan1 = demo_plan(account, before1, sig1, "exit")
    later1 = fixture.outcome(1)
    exit_case = demo_post(account, before1, plan1, later1, "exit", "exit")
    refusal_later = edited(later1, "prices", "T000", 718)
    refusal = demo_post(account, before1, plan1, refusal_later, "refusal", "refusal")
    unknown_execution = demo_post(account, before1, plan1, edited(later1, "prices", "T000", None),
                                  "unknown_execution", None)
    unknown_close = demo_post(account, before1, plan1, edited(refusal_later, "close", "T000", None),
                              "unknown_close", "refusal")

    sig2 = fixture.signal(2)
    after_sale_plan = demo_plan(account, exit_case["state"], sig2, "after_sale")
    retry_plan = demo_plan(account, refusal["state"], sig2, "retry")
    later2 = fixture.outcome(2)
    after_sale = demo_post(account, exit_case["state"], after_sale_plan, later2, "after_sale", "after_sale")
    retry = demo_post(account, refusal["state"], retry_plan, later2, "retry", "retry")
    return [start, exit_case, refusal, unknown_execution, unknown_close, after_sale, retry]


def at_wrap(account, fixture):
    sig299 = fixture.signal(299)
    before299 = separately_funded(sig299, {"T598": 9, "T599": 6, "T000": 7})
    plan299 = demo_plan(account, before299, sig299, "wrap_before")
    old_ring = demo_post(account, before299, plan299, fixture.outcome(299), "wrap_before", "wrap_before")

    sig300 = fixture.signal(300)
    before300 = old_ring["state"]
    plan300 = demo_plan(account, before300, sig300, "wrap_after")
    new_ring = demo_post(account, before300, plan300, fixture.outcome(300), "wrap_after", "wrap_after")
    return [old_ring, new_ring]


def concentration(account, fixture):
    signal = fixture.signal(0)
    before = fixture.initial()
    planned = demo_plan(account, before, signal, "exposure")
    ticket = planned[0]
    later = fixture.outcome(0)
    # Условное исполнение по отметке фиксирует влияние переоценки
    later = {**later, "prices": {**later["prices"], **{issue: ticket["marks"][issue] for issue in ticket["target"]}}}
    case = demo_post(account, before, planned, later, "exposure", "exposure")
    state = case["state"]
    on_signal_marks = {**state, "marks": {issue: ticket["marks"][issue] for issue in state["old"]}}
    return case, dict(after_fills=account.exposure(on_signal_marks), close=account.exposure(state))


def priority(account, fixture):
    signal = fixture.signal(1)
    state = separately_funded(signal, {"T000": 40}, 304_700_000)
    good = demo_plan(account, state, signal, "priority")[0]
    orders = good["package"]["orders"]
    corrupt = {
        "priority": ({"T000": orders["T000"], "T004": (1, 983)}, 9_832_949),
        "maximality": ({"T000": orders["T000"], "T002": (1, 851)}, 8_512_553),
        "reserve": (orders, 17_025_105),
        "current_sale_cash": ({"T000": orders["T000"], "T002": (3, 851)}, 25_537_659),
    }
    stops = {key: capture(lambda: demo_plan(account, state, signal, "priority",
                                           dict(orders=items, reserve=reserve)), "STOP")
             for key, (items, reserve) in corrupt.items()}
    return dict(opening=good["opening"], target=good["target"], package=good["package"],
                ending_unreserved=good["opening"] - good["package"]["reserve"], negative_checks=stops)
