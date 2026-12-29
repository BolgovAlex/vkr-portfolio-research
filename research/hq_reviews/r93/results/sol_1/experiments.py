"""Два старта и два следующих сигнала по отдельным состояниям probe"""

from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path

import decision
from r93_sol1_inputs import MANIFEST, MANIFEST_SHA256, REVIEW, ROUND, load_pinned, pinned_bytes
from risk_interval import first_interval


probe = load_pinned(REVIEW / "r92/probe.py", "bc26f5056e619b7e7e22dadc75580df6d13b3a8f6e6e1f2f15b27e3107637f68")
packet_adapter = load_pinned(REVIEW / "r83/results/sol_1/adapter.py",
                             "b9ee70bf2f8c3a0bf6921bcba93d09e8e4cc2f370bf1ce0e8f169b89f850bb73")
PACKET_FIELDS = ("synthetic", "year", "model", "signal", "date", "active", "account", "marks_cents", "next_session")
CENT_MICRO = decision.r58.CENT_MICRO
FEE_PER_CENT = int(decision.FEE * CENT_MICRO)


def refusal(status: str, key: str, reason: str) -> dict:
    return dict(status=status, issues=[dict(key=key, reason=reason)])


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("повтор ключа в учебном входе")
    return result


def forbidden_value(value):
    raise ValueError(f"неконечное число в учебном входе - {value}")


def case_requests(root: Path) -> tuple[list[dict], dict[str, str], list[dict]]:
    manifest = pinned_bytes(root, MANIFEST, MANIFEST_SHA256)
    hashes = {path: digest for digest, path in (line.split() for line in manifest.decode().splitlines())}
    requests, used, failures = [], {}, []
    for year in decision.YEARS:
        path = ROUND / f"shared/control_{year}.json"
        signal = ""
        try:
            digest = hashes[str(path)]
            raw = pinned_bytes(root, path, digest)
            used[str(path)] = digest
            doc = json.loads(raw, object_pairs_hook=unique_object, parse_constant=forbidden_value)
            if (doc["label"], doc["year"]) != ("SYNTHETIC", year):
                raise ValueError("учебный контроль другого старта")
            dates = sorted(doc["signals"])
            if len(dates) != 12 or dates[0] != f"{int(year) - 1}-12-31":
                raise ValueError("неверный список дат сигналов")
            previous_active = []
            for signal in dates[:2]:
                month = doc["signals"][signal]
                account = probe.isolated_account("M", signal, previous_active, month["marks_cents"])
                requests.append(decision.kit.decision(year, "M", signal, month, doc["template"], account))
                previous_active = month["active"]
        except (ImportError, OSError, ValueError, TypeError, KeyError) as error:
            failures.append(dict(year=year, signal=signal, stage="input", **refusal("STOP", str(path), str(error))))
    return requests, used, failures


def check_packet(request: dict, targets: dict, packet: dict) -> dict:
    account, marks = request["account"], request["marks_cents"]
    held = account["stock"]
    active = set(request["active"])
    order = [*request["active"], *sorted(held.keys() - active)]
    raw = [(sid, held.get(sid, 0), targets[sid]["shares"] - held.get(sid, 0)) for sid in order]
    wanted = sum(change * (105 * marks[sid] // 100) * (CENT_MICRO + FEE_PER_CENT)
                 for sid, _, change in raw if change > 0)
    cash = account["cash_micro"]
    factor = min(Fraction(1), Fraction(cash, wanted)) if wanted else Fraction(1)
    signal_micro = limit_micro = fees_micro = 0
    orders = []
    for sid, old, change in raw:
        if change > 0:
            change = int(change * factor)
        if not change:
            continue
        mark = marks[sid]
        limit = 105 * mark // 100 if change > 0 else (95 * mark + 99) // 100
        orders.append(dict(security_id=sid, held=old, change=change, limit_cents=limit, required_exit=sid not in active))
        if change > 0:
            signal_micro += change * mark * CENT_MICRO
            limit_micro += change * limit * CENT_MICRO
            fees_micro += change * limit * FEE_PER_CENT
    reserve = limit_micro + fees_micro
    if packet != dict(status="OK", orders=orders, reserve_micro=reserve) or reserve > cash:
        key = f'{request["year"]}/{request["signal"]}/packet'
        raise decision.r58.Refusal("STOP", key, "подача R83 расходится с денежной сверкой")
    return dict(buy_signal_micro=signal_micro, buy_limit_micro=limit_micro, buy_limit_premium_micro=limit_micro - signal_micro,
                buy_fee_micro=fees_micro, buy_reserve_micro=reserve, cash_margin_micro=cash - reserve)


@dataclass(frozen=True)
class Case:
    request: dict
    answer: dict
    verification: dict
    packet: dict
    cash: dict
    interval: dict
    stage: str

    @property
    def response(self) -> dict:
        return {"decision": self.answer, "verify": self.verification, "packet": self.packet,
                "interval": self.interval}[self.stage]

    @property
    def first(self) -> bool:
        return self.request["signal"] == f'{int(self.request["year"]) - 1}-12-31'


def evaluate(request: dict) -> Case:
    digest = decision.kit.digest(request)
    answer = decision.process(request)
    if answer["status"] != "OK":
        return Case(request, answer, {}, {}, {}, {}, "decision")
    proof_digest = decision.kit.digest(answer)
    checked = decision.verify(request, answer)
    if digest != answer["request_sha256"] or digest != decision.kit.digest(request) or proof_digest != decision.kit.digest(answer):
        checked = refusal("STOP", "verify", "изменился запрос или свидетельство")
    if checked["status"] != "OK":
        return Case(request, answer, checked, {}, {}, {}, "verify")
    packet_request = {key: request[key] for key in PACKET_FIELDS} | dict(op="packet", targets=answer["targets"])
    packet = packet_adapter.process(packet_request)
    if packet["status"] != "OK":
        return Case(request, answer, checked, packet, {}, {}, "packet")
    try:
        decision.r58.require(digest == decision.kit.digest(request) and proof_digest == decision.kit.digest(answer),
                             "packet", "при подаче изменился запрос или свидетельство")
        cash = check_packet(request, answer["targets"], packet)
    except decision.r58.Refusal as error:
        packet = dict(status=error.status, issues=[error.issue], received=packet)
        return Case(request, answer, checked, packet, {}, {}, "packet")
    interval = {}
    if request["signal"] == f'{int(request["year"]) - 1}-12-31':
        try:
            signal = decision.check_request(request)
            laws = decision.first_laws(signal, request)
            count = answer["targets"][signal.active[decision.AXIS]]["shares"]
            interval = first_interval(signal, laws, count)
        except decision.r58.Refusal as error:
            interval = dict(status=error.status, issues=[error.issue])
        return Case(request, answer, checked, packet, cash, interval, "interval")
    return Case(request, answer, checked, packet, cash, interval, "packet")


def refusal_examples(first: Case, second: Case) -> dict[str, dict]:
    request, answer = first.request, first.answer
    selected = request["active"][decision.AXIS]
    covariance = deepcopy(answer)
    covariance["proof"]["separate/exact"]["covariance"][0][decision.AXIS] = "0"
    floor = deepcopy(answer)
    floor["proof"]["once/binary64"]["positions"][selected]["floor"] += 1
    missing = deepcopy(answer)
    missing["proof"].pop("once/exact")
    changed = deepcopy(request)
    changed["active"][0], changed["active"][1] = changed["active"][1], changed["active"][0]
    without_price = deepcopy(request)
    without_price["marks_cents"].pop(selected)
    return dict(covariance=decision.verify(request, covariance), floor=decision.verify(request, floor),
                missing_proof=decision.verify(request, missing), active_order=decision.process(changed),
                missing_mark=decision.process(without_price), reuse_next_day=decision.verify(second.request, answer))
