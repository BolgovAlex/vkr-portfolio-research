"""Изолированные проверки R58 в обеих закрепленных сборках R73"""

from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from study import BASE_CASH_MICRO, BP, MARK_CENTS, PAYMENT_MICRO, SCOPE, require, reserve_unit


RIGHTS = "r58/results/sol_3/adapter.py"
SUBMISSION = "r58/results/sol_1/adapter.py"
SID = "SYNTHETIC.DIV"
SIGNAL = "2020-03-04"
ORIGIN = "2020-03-05"
AFTER = "2020-03-06"
PLANNED = "2020-03-09"
RELEASE = "2020-03-10"
DAYS = (SIGNAL, ORIGIN, AFTER, PLANNED, RELEASE)
HELD = 5


@contextmanager
def module(path, name):
    spec = spec_from_file_location(name, path)
    loaded = module_from_spec(spec)
    sys.modules[name] = loaded
    try:
        spec.loader.exec_module(loaded)
        yield loaded
    finally:
        del sys.modules[name]


def rights_request(day, held=0, *, per_share=None, rights=(), unsettled=(), coverage=True, duplicate=False):
    meta = dict(signal=SIGNAL, date=day, security_id=SID)
    events = []
    if per_share is not None:
        events.append(dict(meta, event_type="dividends", source_status="cash_amount_and_payable_supported",
                           cash_failure="False", basis_failure="False", usability="CONDITIONAL",
                           cash_per_share_usd=per_share, scheduled_date=PLANNED))
        if duplicate:
            events.append(deepcopy(events[0]))
    stock, marks = ({SID: held}, {SID: MARK_CENTS}) if held else ({}, {})
    marked = held * MARK_CENTS * 10_000
    claims = sum(row["amount_micro"] for row in [*rights, *unsettled])
    account = dict(model="H", date=DAYS[DAYS.index(day) - 1], cash_micro=BASE_CASH_MICRO, stock=stock,
                   marks_cents=marks, nav_micro=BASE_CASH_MICRO + marked + claims,
                   rights=deepcopy(list(rights)), unsettled=deepcopy(list(unsettled)))
    return dict(op="rights", model="H", signal=SIGNAL, date=day, days=list(DAYS), account=account,
                universe=[dict(signal=SIGNAL, security_id=SID, active="1")],
                coverage=[dict(meta, event_rows=str(len(events)),
                               source_observation="REPORTED" if events else "NO_SOURCE_ROW")] if coverage else [],
                events=events)


def run_rights(process, bp):
    rows = []

    def observe(label, request, after, expectation):
        before = deepcopy(request)
        result = process(request)
        require(request == before and result["status"] == expectation, (bp, label, result))
        prior = sum(row["amount_micro"] for row in request["account"]["rights"])
        earned, paid = (result.get(k) for k in ("earned_micro", "paid_micro"))
        pending = None
        if expectation == "OK":
            pending = sum(row["amount_micro"] for row in result["rights"])
            require(prior + earned - paid == pending, (bp, label, "rights identity"))
        reasons = ",".join(i["reason"] for i in result.get("issues", []))
        rows.append(dict(scope=SCOPE, bp=bp, case=label, date=request["date"], security_id=SID,
                         quantity_before=request["account"]["stock"].get(SID, 0), quantity_after_close=after,
                         prior_rights_micro=prior, source_amount_per_share_usd=request["events"][0]["cash_per_share_usd"]
                         if request["events"] else None, earned_micro=earned, paid_micro=paid,
                         remaining_rights_micro=pending, model_credit_close=request["date"] if paid else None,
                         actual_spendability=result.get("actual_spendability", "UNKNOWN"),
                         status=result["status"], reason=reasons, coverage_sha256=result.get("coverage_sha256")))
        return result

    sold = observe("HELD_BEFORE_ORIGIN_SOLD_AT_CLOSE", rights_request(ORIGIN, HELD, per_share="0.11"), 0, "OK")
    require(sold["earned_micro"] == PAYMENT_MICRO and sold["paid_micro"] == 0, (bp, "accrual"))
    # Это заданный изолированный снимок после продажи, с отдельной суммой к расчету
    sale_pending = [dict(security_id=SID, origin=ORIGIN, release=RELEASE, amount_micro=HELD * MARK_CENTS * (10_000 - bp))]
    held_right = observe("AFTER_SALE_BEFORE_PAYMENT",
                         rights_request(AFTER, rights=sold["rights"], unsettled=sale_pending), 0, "OK")
    payment = observe("PAYMENT_CLOSE_AFTER_SALE",
                      rights_request(PLANNED, rights=held_right["rights"], unsettled=sale_pending), 0, "OK")
    require(payment["paid_micro"] == PAYMENT_MICRO and not payment["rights"], (bp, "paid from carried right"))

    bought = observe("BOUGHT_AT_ORIGIN_CLOSE", rights_request(ORIGIN, per_share="0.11"), HELD, "OK")
    after_buy = observe("AFTER_SAME_DAY_ACQUISITION", rights_request(AFTER, HELD, rights=bought["rights"]), HELD, "OK")
    zero = observe("EXPLICIT_ZERO_AMOUNT", rights_request(ORIGIN, HELD, per_share="0.00"), HELD, "OK")
    require(bought["earned_micro"] == after_buy["earned_micro"] == zero["earned_micro"] == 0, (bp, "zero"))
    require(len(zero["earned"]) == 1 and zero["earned"][0]["amount_micro"] == 0, (bp, "explicit zero record"))

    observe("MISSING_COVERAGE", rights_request(ORIGIN, HELD, per_share="0.11", coverage=False), None, "UNKNOWN")
    observe("MISSING_AMOUNT", rights_request(ORIGIN, HELD, per_share=""), None, "UNKNOWN")
    observe("DUPLICATE_EVENT", rights_request(ORIGIN, HELD, per_share="0.11", duplicate=True), None, "STOP")
    return rows


def assemblies(hq):
    units, report, proofs = {}, [], []
    with TemporaryDirectory(prefix="r73-sol3-") as temp, module(hq / "r73/assemble.py", "r73_sol3_build") as assembly:
        for bp in BP:
            build = assembly.build(Path(temp) / str(bp), bp)
            rights_sha = sha256((build / RIGHTS).read_bytes()).hexdigest()
            reserve_sha = sha256((build / SUBMISSION).read_bytes()).hexdigest()
            with module(build / RIGHTS, f"r73_sol3_rights_{bp}") as rights, \
                 module(build / SUBMISSION, f"r73_sol3_reserve_{bp}") as submission:
                require(submission.FEE_BP == bp, (bp, "isolated tariff"))
                limit = submission.limit_cents(MARK_CENTS, 1)
                unit = submission.purchase_micro(limit)
                require(limit == 105 * MARK_CENTS // 100 and unit == reserve_unit(limit, bp), (bp, "reserve identity"))
                units[bp] = unit
                proofs.extend(run_rights(rights.process, bp))
            count = assembly.verify(build, bp)
            report.append(dict(scope=SCOPE, bp=bp, files_verified=count, rights_sha256=rights_sha,
                               reserve_helpers_sha256=reserve_sha, mark_cents=MARK_CENTS, buy_limit_cents=limit,
                               reserve_unit_micro=unit, status="OK"))
    require(report[0]["rights_sha256"] == report[1]["rights_sha256"], "rights module differs across tariffs")
    require(report[0]["reserve_helpers_sha256"] != report[1]["reserve_helpers_sha256"], "reserve modules must differ")
    by_rate = [[{k: v for k, v in row.items() if k != "bp"} for row in proofs if row["bp"] == bp] for bp in BP]
    require(by_rate[0] == by_rate[1], "rights outcomes differ across tariffs")
    return units, report, proofs
