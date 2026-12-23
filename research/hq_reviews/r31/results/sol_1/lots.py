"""Границы целого лота при удвоении того же непрерывного решения"""

from fractions import Fraction
import json
from math import floor
from typing import TypedDict

from .arithmetic import restrict
from .own import DENIED, TEST
from .sources import PILOT, R30_ASTRA, SEMANTIC_CASES, digest, require, verify


LOT_FIELDS = ("scope", "authorization", "model", "signal", "security_id", "rule", "status",
              "relative_lower", "relative_upper", "extra_lower", "extra_upper", "reason")
CASH_FIELDS = ("scope", "authorization", "model", "signal", "case", "status", "nav_usd", "nav_doubled_usd",
               "weight_check", "determined_lots", "unknown_lots", "settled_usd", "before_reserve_usd",
               "after_reserve_usd", "free_after_reserve_usd", "buy_shares_before", "buy_shares_after")


class RelativeBounds(TypedDict):
    relative_lower: str
    relative_upper: str
    extra_lower: int
    extra_upper: int
    status: str


def relative_bounds(lower, upper, base_quantity) -> RelativeBounds:
    """Интервал 2x относительно 2 floor(x) и пределы добавки"""
    require(0 <= lower <= upper and floor(lower) == floor(upper) == base_quantity,
            ("lots",), "границы не подтверждают исходное целое")
    lo, hi = 2 * (lower-base_quantity), 2 * (upper-base_quantity)
    extra_lo, extra_hi = floor(lo), floor(hi)
    return RelativeBounds(relative_lower=str(lo), relative_upper=str(hi), extra_lower=extra_lo, extra_upper=extra_hi,
                          status="PASS" if extra_lo == extra_hi else "UNKNOWN")


def _book_evidence(samples, sample, packet):
    slot = sample.slot
    model, signal = slot["model"], slot["signal"]
    base = f"{PILOT}/decisions/{model}_{signal}"
    lock = json.loads(packet.lock)
    ids = lock["ids"]
    matrices = {kind: item["matrix_sha256"] for kind, item in lock["matrices"].items()}
    report = samples.receipts[slot["slot"]]
    require(report["math_status"] == "PASS" and int(report["certificates"]) == 4,
            (model, signal), "четыре исходных свидетельства не приняты", "UNKNOWN")
    raw = samples.inputs.read(f"{base}/targets.csv")
    verify(raw, report["targets_sha256"], (model, signal), "архивных целых для сверки")
    targets = samples.api.rows(raw, samples.api.TARGETS)
    if model in ("H", "B"):
        data = json.loads(samples.inputs.read(f"{base}/proof.json"))
        require([f"{r['interp']}/{r['current']}" for r in data] == SEMANTIC_CASES and
                all(len(r["x"]) == len(ids) and matrices[r["interp"]] == r["matrix_sha256"] for r in data),
                (model, signal), "свидетельство другого набора матриц")
        bounds = {sid: [tuple(map(Fraction, r["x"][i])) for r in data] for i, sid in enumerate(ids)}
    else:
        data = json.loads(samples.inputs.read(f"{base}/certificates.json"))
        cases = data["cases"]
        require(data["status"] == "PASS" and set(cases) == set(SEMANTIC_CASES) and
                all(r["proof"]["status"] == "CERTIFIED" and matrices[k.split("/")[0]] == r["matrix_sha256"]
                    for k, r in cases.items()), (model, signal), "свидетельство Марковица другой задачи")
        bounds = {sid: [(Fraction(r["proof"]["positions"][sid]["weight"]),)*2 for r in cases.values()] for sid in ids}
    return targets, bounds


def _check_scale(samples, sample, original, scaled_rows, diagnostics):
    model, signal = sample.slot["model"], sample.slot["signal"]
    key = model, signal
    twin, raw = samples.doubled(sample)
    stamp = scaled_rows[key]
    scope = diagnostics[key]
    verify(raw, stamp["inventory_sha256"], key, "внешней удвоенной описи Astra")
    doubled = samples.inputs.bind_own(twin, raw, stamp["inventory_sha256"])
    require((twin.state["nav_usd"], stamp["factor"], stamp["scope"]) ==
            (stamp["nav_usd"], "2", "SYNTHETIC_ISOLATED"), key, "другой удвоенный счет")
    require((scope["math_status"], scope["certificates"], scope["authorization"], scope["action_status"]) ==
            ("PASS", "4", DENIED, "STOP") and scope["packet_lock_sha256"] == digest(doubled.packet.lock)
            and scope["inventory_sha256"] == doubled.inventory_sha256,
            key, "нет свидетельства на удвоенном счете", "UNKNOWN")
    nav = Fraction(sample.account.state["nav_usd"])
    twice = Fraction(twin.state["nav_usd"])
    require(twice == 2*nav and doubled.packet.matrices == original.packet.matrices and
            doubled.packet.files["forecast.json"] == original.packet.files["forecast.json"] and
            doubled.packet.files["marks.csv"] == original.packet.files["marks.csv"],
            key, "прогноз, отметки или NAV изменились вне масштаба")
    for field in ("settled_usd", "unsettled_usd", "rights_usd"):
        require(Fraction(sample.account.state[field])/nav == Fraction(twin.state[field])/twice,
                key, "изменилась доля денежного компонента")
    for single, double in zip(sample.account.holdings, twin.holdings, strict=True):
        require((single["security_id"], single["mark_usd"]) == (double["security_id"], double["mark_usd"])
                and Fraction(single["held_shares"])*Fraction(single["mark_usd"])/nav ==
                Fraction(double["held_shares"])*Fraction(double["mark_usd"])/twice,
                (*key, single["security_id"]), "изменился вес позиции")
    return twin, nav, twice


def _cash_record(samples, fields, case, instruments, goals, settled):
    if goals is None:
        return dict(fields, case=case, status="UNKNOWN", settled_usd=settled, before_reserve_usd="",
                    after_reserve_usd="", free_after_reserve_usd="", buy_shares_before="", buy_shares_after="")
    key = fields["model"], fields["signal"]
    diagnostics, cash = restrict(samples.inputs.r20, key, instruments, goals, settled)
    return dict(fields, case=case, status="PASS", **{k: samples.ledger.text(v) for k, v in cash.items()},
                buy_shares_before=sum(max(0, r["raw"]) for r in diagnostics),
                buy_shares_after=sum(max(0, r["cash_limited"]) for r in diagnostics))


def analyze(samples):
    """Сверить весовые границы и сравнить резервы без выдачи целых таблиц"""
    inputs = samples.inputs
    scaled = {(r["model"], r["signal"]): r for r in samples.rows(f"{R30_ASTRA}/scaled.csv")}
    accepted = {(r["model"], r["signal"]): r for r in samples.rows(f"{R30_ASTRA}/output/diagnostics.csv")
                if r["case"] == "SCALED"}
    bounds_rows, cash_rows, summary = [], [], {}
    for slot_id in ("4", "5", "6"):
        sample = samples.account(slot_id)
        model, signal = sample.slot["model"], sample.slot["signal"]
        key = model, signal
        original = inputs.bind_own(sample.account, sample.inventory, sample.inventory_sha256)
        twin, nav, twice = _check_scale(samples, sample, original, scaled, accepted)
        targets, bounds = _book_evidence(samples, sample, original.packet)
        instruments = {r["security_id"]: (r["held_shares"], r["mark_usd"]) for r in twin.holdings}
        archive = {row["security_id"]: row for row in targets}
        require(len(archive) == len(targets) and archive.keys() == instruments.keys()
                and all((r["model"], r["signal"]) == key for r in targets), key, "архивный набор выпусков изменен")
        baseline, mechanical = {}, {}
        changed = 0
        for sid, (held_double, mark) in sorted(instruments.items()):
            row = archive[sid]
            qty, rule = int(row["target_shares"]), row["rule_status"]
            require(rule in ("CELL", "HOLD"), (*key, sid), "нет принятого исходного количества", "UNKNOWN")
            if rule == "HOLD":
                require(int(held_double) == 2*qty and qty > 0 and sid in bounds, (*key, sid), "неверный HOLD")
                result = relative_bounds(Fraction(qty), Fraction(qty), qty)
                reason = "строгое удержание четырех свидетельств"
            elif sid not in bounds:
                require(qty == 0 and int(held_double) > 0, (*key, sid), "неверный выход")
                result = relative_bounds(Fraction(), Fraction(), 0)
                rule = "EXIT"
                reason = "обязательный выход вне активного состава"
            else:
                intervals = bounds[sid]
                require(all(0 <= lo <= hi for lo, hi in intervals), (*key, sid), "неверный интервал веса")
                lower = min(lo for lo, _ in intervals) * nav / Fraction(mark)
                upper = max(hi for _, hi in intervals) * nav / Fraction(mark)
                result = relative_bounds(lower, upper, qty)
                reason = ("одна целая часть по четырем границам" if result["status"] == "PASS"
                          else "границы пересекают пол-лот исходного масштаба")
            baseline[sid] = row["rule_status"], str(2 * qty)
            if result["status"] == "PASS":
                changed += result["extra_lower"]
                mechanical[sid] = row["rule_status"], str(2 * qty + result["extra_lower"])
            bounds_rows.append(dict(scope=TEST, authorization=DENIED, model=model, signal=signal,
                                    security_id=sid, rule=rule, reason=reason, **result))
        missing = len(instruments) - len(mechanical)
        summary[model] = dict(positions=len(instruments), extra_one=changed, unknown=missing)
        facts = dict(scope=TEST, authorization=DENIED, model=model, signal=signal,
                     nav_usd=samples.ledger.text(nav), nav_doubled_usd=samples.ledger.text(twice),
                     weight_check="PASS", determined_lots=len(mechanical), unknown_lots=missing)
        cash_rows.extend(_cash_record(samples, facts, name, instruments, goals, twin.state["settled_usd"])
                         for name, goals in (("DOUBLE_INTEGER", baseline), ("FLOOR_DOUBLE", None if missing else mechanical)))

    return bounds_rows, cash_rows, summary


def artificial(samples):
    """Два независимых лимита покупок и интервал, пересекающий пол-лот"""
    key = dict(scope=TEST, authorization=DENIED, model="EXAMPLE", signal="")
    values = {"A": Fraction(8, 5), "B": Fraction(11, 10)}
    lots = [dict(key, security_id=sid, rule="CELL", reason="точная искусственная доля",
                 **relative_bounds(x, x, floor(x))) for sid, x in values.items()]
    lots.append(dict(key, security_id="INTERVAL", rule="CELL", reason="старая целая часть верна, удвоенная неизвестна",
                     **relative_bounds(Fraction(7, 5), Fraction(3, 2), 1)))
    instruments = {sid: ("0", "95.24") for sid in values}
    facts = dict(key, nav_usd="", nav_doubled_usd="", weight_check="", determined_lots=2, unknown_lots=0)
    cash = [_cash_record(samples, facts, name, instruments, goals, "400.12") for name, goals in (
        ("DOUBLE_INTEGER", {sid: ("CELL", str(2 * floor(x))) for sid, x in values.items()}),
        ("FLOOR_DOUBLE", {sid: ("CELL", str(floor(2*x))) for sid, x in values.items()}),
    )]
    require([(r["before_reserve_usd"], r["after_reserve_usd"], r["buy_shares_after"]) for r in cash] ==
            [("400.12", "400.12", 4), ("500.15", "300.09", 3)],
            ("lots", "EXAMPLE"), "искусственный резерв отличается")
    return lots, cash
