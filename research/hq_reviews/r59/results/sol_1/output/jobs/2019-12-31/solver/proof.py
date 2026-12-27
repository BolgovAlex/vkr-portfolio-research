"""Четыре постановки и проверка заданной грани из R22"""

from dataclasses import dataclass
from fractions import Fraction

from . import account as r21
from .certificate import Face, certify, covariance_pivots, moments
from .scenarios import build

CASES = r21.CASES
TARGETS = r21.TARGETS
Refusal = r21.Refusal
require = r21.require


@dataclass(frozen=True)
class Case:
    names: tuple[str, ...]
    current: dict[str, Fraction]
    law: tuple
    pivots: list[Fraction]
    matrix_sha256: str
    key: tuple[str, ...] = ()


def form_problem(account, document):
    try:
        names, matrices = build(document, account.signal, account.active)
    except (TypeError, ValueError, KeyError) as err:
        raise Refusal("STOP", account.key, f"forecast.json: {err}") from None

    exact = r21.exact_current(account)
    current = {
        "exact": exact,
        "binary64": {sid: Fraction(float(weight)) for sid, weight in exact.items()},
    }
    cases = {}
    for interpolation in r21.INTERPOLATIONS:
        matrix = matrices[interpolation]
        law = moments(matrix, names)
        pivots = covariance_pivots(law[2])
        digest = r21.matrix_hash(matrix)
        for representation in r21.REPRESENTATIONS:
            name = f"{interpolation}/{representation}"
            cases[name] = Case(names, current[representation], law, pivots, digest, (*account.key, name))
    return cases


def given_face(case, labels, risky_active):
    require(labels is not None, case.key, "нет меток грани", "UNKNOWN")
    require(isinstance(labels, dict), case.key, "неверный формат меток грани")
    for sid, label in labels.items():
        require(sid in case.names and isinstance(label, str) and label in r21.LABELS,
                (*case.key, sid), "неверная метка грани")
    for sid in case.names:
        require(sid in labels, (*case.key, sid), "нет метки выпуска", "UNKNOWN")
    require(risky_active is not None, case.key, "нет признака общего потолка", "UNKNOWN")
    require(type(risky_active) is bool, case.key, "неверный признак общего потолка")
    return Face(labels, risky_active)


def exact_face(case, labels, risky_active):
    return certify(case.names, case.current, given_face(case, labels, risky_active), case.law, case.pivots)


def target_rows(account, exact_proofs):
    without_proof = [name for name in CASES if exact_proofs.get(name, {}).get("status") != "CERTIFIED"]
    if without_proof:
        return [], [{"key": (*account.key, name), "reason": "нет точного сертификата"}
                    for name in without_proof]

    rows, issues = [], []
    for sid in sorted(account.held):
        details = {name: exact_proofs[name]["positions"][sid] for name in CASES}
        status, quantity, quantities = r21.certified_target(details, account, sid)
        key = *account.key, sid
        if status == "UNKNOWN":
            issues.append({"key": key, "reason": "нет общего целого и строгого удержания",
                           "mechanical_lots": quantities})
        else:
            rows.append((*key, status, quantity))
    return ([] if issues else rows), issues


def load_problem(source):
    account = r21.load_account(source)
    document = r21.json_document(source / "forecast.json", account.key, "UNKNOWN")
    return account, form_problem(account, document)
