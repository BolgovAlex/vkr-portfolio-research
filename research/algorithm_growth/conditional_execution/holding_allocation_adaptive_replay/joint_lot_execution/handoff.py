"""Пакет второй заявки и проверка независимой квитанции до выдачи ленты."""

import json
from hashlib import sha256
from subprocess import check_output
from uuid import uuid4

import numpy as np

from .reproduce import HERE, REPO, checksum
from .selection import ROLES

FILES = (
    "first-decision.json",
    "common-book.json",
    "second-decision.json",
    "second-admission.json",
    "second-inputs.json",
    "second-window.npy",
)
CODE_FILES = (
    "PROTOCOL.md",
    "manifest.json",
    "run.py",
    "planning.py",
    "selection.py",
    "attribution.py",
    "reproduce.py",
    "handoff.py",
    "review.py",
    "archive_wire.py",
)
AWAITING_REVIEW = "awaiting_independent_review"
REVIEW_KIND = "p37-a2-independent-recalculation"


def payload(value):
    return (
        json.dumps(value, default=str, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()


def digest(value):
    return sha256(payload(value)).hexdigest()


def write_receipt(out, name, data):
    body = payload(data)
    path = out / (name + ".json")
    with path.open("xb") as stream:
        stream.write(body)
    return path, sha256(body).hexdigest()


def check_receipt(receipt):
    path, expected = receipt
    if checksum(path) != expected:
        raise ValueError(f"Изменилась замороженная квитанция {path}")


def read_json(path):
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise TypeError(f"Ожидался объект JSON в {path}")
    return value


def code_identity():
    return {
        "commit": check_output(
            ["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True
        ).strip(),
        "sha256": {name: checksum(HERE / name) for name in CODE_FILES},
    }


def start_attempt(out, identity, phase):
    write_receipt(out, "attempt", {"id": uuid4().hex, "code": identity, "phase": phase})


def save_second_inputs(out, archive, signal):
    names, history = archive.windows[signal.day]
    write_receipt(
        out,
        "second-inputs",
        {
            "names": names,
            "signal_date": signal.day,
            "design_seed": archive.design_seeds[signal.day],
            "risk_seed": signal.seed,
            "config": archive.config,
            "rule": archive.rule,
            "profile": archive.profile,
            "grid": archive.grid,
            "policy_settings": archive.policy_settings,
        },
    )
    with (out / "second-window.npy").open("xb") as stream:
        np.save(stream, history, allow_pickle=False)


def frozen_files(out):
    return {name: checksum(out / name) for name in FILES}


def binding(out, identity):
    attempt = read_json(out / "attempt.json")
    if (
        attempt.get("code") != identity
        or attempt.get("phase") != "freeze"
        or not attempt.get("id")
    ):
        raise ValueError("Заморозка относится к другому коду или фазе")
    files = frozen_files(out)
    decision = read_json(out / "second-decision.json")
    admission = read_json(out / "second-admission.json")
    orders = decision["orders"]
    roles = {role: digest(rows) for role, rows in orders.items()}
    if set(roles) != set(ROLES) or decision["order_sha256_by_role"] != roles:
        raise ValueError("Набор ролей или контрольная сумма пакета расходится")
    admitted = admission["admitted"]
    if (
        admission["decision_sha256"] != files["second-decision.json"]
        or admission["rejected"]
        or set(admitted) != set(roles.values())
        or any(admitted[key]["orders"] != orders[role] for role, key in roles.items())
    ):
        raise ValueError("Допуск расходится с пакетами второй заявки")
    return {
        "attempt_sha256": checksum(out / "attempt.json"),
        "code": identity,
        "files_sha256": files,
        "order_sha256_by_role": roles,
    }


def sealed(out, identity):
    actual = binding(out, identity)
    result = read_json(out / "result.json")
    if result.get("status") != AWAITING_REVIEW or result.get("handoff") != actual:
        raise ValueError("Изменился пакет заморозки после записи первой фазы")
    return actual


def review_receipt(binding_value):
    return {"kind": REVIEW_KIND, "status": "passed", "binding": binding_value}


def require_review(frozen, receipt_path, identity):
    actual = sealed(frozen, identity)
    if read_json(receipt_path) != review_receipt(actual):
        raise ValueError(
            "Квитанция независимого пересчета относится к другому пакету или коду"
        )
    return actual


def verify_replayed_files(out, expected):
    for name in FILES:
        if checksum(out / name) != expected["files_sha256"][name]:
            raise ValueError(f"Повтор первой фазы расходится в {name}")
