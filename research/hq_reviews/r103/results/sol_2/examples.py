"""Фиксированные ответы для отдельных проверок стыка Sol 2"""

from account import load_state, save_state, step
from availability import rows


def line(path, date, strings):
    for row in rows(path):
        if row["month"] == date:
            return {k: v if k in strings else int(v) for k, v in row.items()}
    raise ValueError(f"UNKNOWN TEST/{date}")


def inputs(shared, date):
    return (line(shared / "test_signal.csv", date, {"month", "h", "b"}),
            line(shared / "test_later.csv", date, {"month"}))


def stub_result(submitted, filled, reserve=0, paid=0, sale=0, fee=0):
    return dict(submitted=submitted, filled=filled, reserve=reserve, paid=paid, sale=sale, fee=fee)


def exact_stubs(destination, earned, result, calls):
    """Фиксированный ответ на заранее выбранный учебный случай"""
    def available(cash, sale, right):
        calls["available"] = [cash, sale, right]
        return cash+sale+right

    def target(nav, old, codes):
        calls["target"] = [nav, old, codes]
        return destination

    def accrue(old, units):
        calls["accrue"] = [old, units]
        return earned

    def fill(old, target, cash, prices):
        calls["fill"] = [old, target, cash, prices]
        return result

    return target, accrue, available, fill


def simulate(shared):
    december, dec_later = inputs(shared, "2020-12")
    january, jan_later = inputs(shared, "2021-01")
    start = dict(cash=10_000_000, sale=5_000_000, right=2_000_000, old=(4,3))
    dec_result = stub_result((0,-3),(0,-3),sale=59_982_000,fee=18_000)
    dec_calls = {}
    december_end, dec_detail = step(start, december, dec_later, "H", *exact_stubs((4,0),1_300_000,dec_result,dec_calls))
    saved = save_state(december_end)
    resumed = load_state(saved)

    h_calls = {}
    buy_result = stub_result((1,0),(1,0),10_013_003,10_013_003,fee=3_003)
    january_end, jan_detail = step(resumed, january, jan_later, "H", *exact_stubs((5,0),0,buy_result,h_calls))
    unbroken = step(december_end, january, jan_later, "H", *exact_stubs((5,0),0,buy_result,{}))
    if (january_end,jan_detail) != unbroken:
        raise AssertionError("Сохранение на границе года меняет шаг")

    altered_calls = {}
    changed_prices = dict(jan_later,price_a=1002)
    _, denied = step(resumed, january, changed_prices, "H",
                     *exact_stubs((5,0),0,stub_result((1,0),(0,0),reserve=10_013_003),altered_calls))
    b_calls = {}
    b_result = stub_result((-4,1),(-4,1),20_026_006,20_006_000,40_027_988,18_012)
    _, b_detail = step(resumed, january, jan_later, "B", *exact_stubs((0,1),0,b_result,b_calls))
    if h_calls["target"] != altered_calls["target"] or h_calls["target"][:2] != b_calls["target"][:2]:
        raise AssertionError("Цена следующего шага изменила целевой вход")

    failures = {}
    for name, result in (
        ("broken_cash", dict(buy_result,paid=10_012_000)),
        ("broken_stock", dict(buy_result,filled=(2,0))),
    ):
        try:
            step(resumed,january,jan_later,"H",*exact_stubs((5,0),0,result,{}))
        except ValueError as exc:
            failures[name] = str(exc)
        else:
            raise AssertionError("Несогласованное состояние принято")
    try:
        step(resumed,january,dict(jan_later,price_a=None),"H",*exact_stubs((5,0),0,buy_result,{}))
    except ValueError as exc:
        failures["missing_price"] = str(exc)
    else:
        raise AssertionError("Пропуск цены принят")
    if save_state(resumed) != saved:
        raise AssertionError("Отказ изменил сохраненное состояние")

    return saved, dict(
        scope="TEST_STUBS_ONLY", december=dec_detail, december_state=december_end, january=jan_detail,
        january_state=january_end, changed_price=denied, alternate_model_b=b_detail,
        call_trace=dict(december=dec_calls,january_h=h_calls,january_h_changed=altered_calls,january_b=b_calls),
        checkpoint_replay="PASS", failure_probes=failures, state_kept_on_failure=True,
    )
