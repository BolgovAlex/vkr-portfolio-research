"""Подготовить задачу и проверить заданную грань на точных дробях"""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from research.hq_reviews.r21.results.sol_1 import run as r21

CASES = r21.CASES
TARGETS = r21.TARGETS
Refusal = r21.Refusal
require = r21.require
INPUTS = ("state.csv", "holdings.csv", "marks.csv", "forecast.json")


@dataclass(frozen=True)
class Case:
    names: tuple[str, ...]
    current: dict[str, Fraction]
    law: tuple
    pivots: list[Fraction]
    matrix_sha256: str
    key: tuple[str, ...] = ()


def load_problem(source):
    source = Path(source)
    for name in INPUTS:
        if not (source / name).is_file():
            key = (source.name, name)
            if name != "state.csv":
                states = r21.table(source / "state.csv", r21.STATE)
                if len(states) == 1:
                    key = states[0]["model"], states[0]["signal"], name
            raise Refusal("UNKNOWN", key, f"отсутствует вход {name}")

    account = r21.load_account(source)
    document = r21.json_document(source / "forecast.json", account.key, "UNKNOWN")
    try:
        names, matrices = r21.build(document, account.signal, account.active)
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
        law = r21.moments(matrix, names)
        pivots = r21.covariance_pivots(law[2])
        digest = r21.matrix_hash(matrix)
        for representation in r21.REPRESENTATIONS:
            name = f"{interpolation}/{representation}"
            cases[name] = Case(names, current[representation], law, pivots, digest, (*account.key, name))
    return account, cases


def exact_face(case, labels, risky_active):
    require(labels is not None, case.key, "нет меток грани", "UNKNOWN")
    require(isinstance(labels, dict), case.key, "неверный формат меток грани")
    for sid, label in labels.items():
        require(sid in case.names and isinstance(label, str) and label in r21.LABELS,
                (*case.key, sid), "неверная метка грани")
    for sid in case.names:
        require(sid in labels, (*case.key, sid), "нет метки выпуска", "UNKNOWN")
    require(risky_active is not None, case.key, "нет признака общего потолка", "UNKNOWN")
    require(type(risky_active) is bool, case.key, "неверный признак общего потолка")
    # Архивный капитал не передается в точную систему
    face = r21.Face(labels, risky_active, None, {})
    return r21.certify(case.names, case.current, face, case.law, case.pivots)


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
