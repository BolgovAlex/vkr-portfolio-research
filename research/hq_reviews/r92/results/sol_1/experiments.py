"""24 независимых проверенных сигнала без связанной торговой цепочки"""

from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

from analysis_cash import Measurements, measure
import decision
from r92_sol1_inputs import MANIFEST, MANIFEST_HASH, REVIEW_DIR, ROUND, load_pinned, pinned_bytes


probe = load_pinned(ROUND / "probe.py", "bc26f5056e619b7e7e22dadc75580df6d13b3a8f6e6e1f2f15b27e3107637f68")
packet_adapter = load_pinned(REVIEW_DIR / "r83/results/sol_1/adapter.py",
                             "b9ee70bf2f8c3a0bf6921bcba93d09e8e4cc2f370bf1ce0e8f169b89f850bb73")
PACKET_FIELDS = ("synthetic", "year", "model", "signal", "date", "active", "account", "marks_cents", "next_session")


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("повтор ключа в учебном входе")
    return result


def forbidden_value(value):
    raise ValueError(f"неконечное число в учебном входе - {value}")


def case_requests(root: Path) -> tuple[list[dict], dict[str, str], list[dict]]:
    manifest = pinned_bytes(root, MANIFEST, MANIFEST_HASH)
    hashes = {path: digest for digest, path in (line.split() for line in manifest.decode().splitlines())}
    controls, used, failures = [], {}, []
    for year in decision.YEARS:
        path = ROUND / f"shared/control_{year}.json"
        signal = ""
        try:
            digest = hashes[str(path)]
            raw = pinned_bytes(root, path, digest)
            used[str(path)] = digest
            doc = json.loads(raw, object_pairs_hook=unique_object, parse_constant=forbidden_value)
            if (doc["label"], doc["year"]) != ("SYNTHETIC", year):
                raise ValueError(f"{year} - учебный контроль другого старта")
            signals = sorted(doc["signals"].items())
            if len(signals) != 12 or signals[0][0] != f"{int(year) - 1}-12-31":
                raise ValueError(f"{year} - неверный набор дат сигналов")
            previous_active = []
            for signal, month in signals:
                account = probe.isolated_account("M", signal, previous_active, month["marks_cents"])
                controls.append(decision.kit.decision(year, "M", signal, month, doc["template"], account))
                previous_active = month["active"]
        except (ImportError, OSError, ValueError, TypeError, KeyError) as error:
            reason = "недоступна привязка срезов" if isinstance(error, OSError) else str(error)
            failures.append(dict(year=year, signal=signal, stage="input", **refusal("STOP", str(path), reason)))
    return controls, used, failures


def packet_request(request: dict, targets: dict) -> dict:
    return {field: request[field] for field in PACKET_FIELDS} | dict(op="packet", targets=targets)


def refusal(status: str, key: str, reason: str) -> dict:
    return dict(status=status, issues=[dict(key=key, reason=reason)])


@dataclass(frozen=True)
class Case:
    request: dict
    answer: dict
    verification: dict
    packet: dict
    measurements: Measurements | None
    stage: str

    @property
    def status(self) -> str:
        return {"decision": self.answer, "verify": self.verification, "packet": self.packet}[self.stage]["status"]


def evaluate(request: dict) -> Case:
    request_digest = decision.kit.digest(request)
    answer = decision.process(request)
    if answer["status"] != "OK":
        return Case(request, answer, {}, {}, None, "decision")
    evidence_digest = decision.kit.digest(answer)
    verification = decision.verify(request, answer)
    if verification["status"] != "OK":
        return Case(request, answer, verification, {}, None, "verify")
    if (decision.kit.digest(request) != request_digest or request_digest != answer["request_sha256"]
            or decision.kit.digest(answer) != evidence_digest):
        error = refusal("STOP", "verify", "проверка изменила запрос или свидетельство")
        return Case(request, answer, error, {}, None, "verify")
    packet = packet_adapter.process(packet_request(request, answer["targets"]))
    if packet["status"] != "OK":
        return Case(request, answer, verification, packet, None, "packet")
    try:
        if (decision.kit.digest(request) != request_digest or request_digest != answer["request_sha256"]
                or decision.kit.digest(answer) != evidence_digest):
            raise ValueError("изменились вход или свидетельство при подаче")
        measurements = measure(request, answer, packet)
    except ValueError as error:
        return Case(request, answer, verification, refusal("STOP", "packet/reserve", str(error)), None, "packet")
    return Case(request, answer, verification, packet, measurements, "packet")


def refusal_examples(case: Case) -> dict[str, dict]:
    date, req = case.request["signal"], case.request
    if case.status != "OK":
        return {"base": dict(signal=date, status=case.status)}
    sid = req["active"][0]
    changed = deepcopy(req)
    changed["marks_cents"][sid] += 1
    missing = deepcopy(req)
    missing["marks_cents"].pop(sid)
    proof = deepcopy(case.answer)
    proof["proof"]["separate/exact"]["positions"][sid]["cap_multiplier"] = "0"
    absent = deepcopy(case.answer)
    absent["proof"].pop("once/binary64")
    context, _ = decision.build_context(req)
    counts = {name: {code: row["floor"] for code, row in variant["positions"].items()}
              for name, variant in case.answer["proof"].items()}
    counts["once/binary64"][sid] += 1
    try:
        decision.one_target(context, counts)
    except decision.r58.Refusal as error:
        ambiguity = dict(status=error.status, issues=[error.issue], scope="ARITHMETIC_PROBE_ONLY")
    else:
        ambiguity = refusal("STOP", "targets", "контроль допустил различие целых")
    return {"changed_mark": decision.process(changed), "missing_mark": decision.process(missing),
            "changed_multiplier": decision.verify(req, proof), "missing_representation": decision.verify(req, absent),
            "ambiguous_integer": ambiguity}
