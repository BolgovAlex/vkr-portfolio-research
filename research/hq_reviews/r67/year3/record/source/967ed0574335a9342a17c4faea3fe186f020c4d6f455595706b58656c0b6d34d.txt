"""Один численный вызов на представление, только при отдельном допуске"""

from .proof import CASES, Refusal, exact_face


def certify_cases(account, cases, discover):
    proposed, certified, issues = {}, {}, []
    for name in CASES:
        case = cases[name]
        candidate = discover(case)
        proposed[name] = candidate
        labels, risky_active = candidate.get("labels"), candidate.get("risky_active")
        if candidate["status"] == "HYPOTHESIS":
            try:
                proof = exact_face(case, labels, risky_active)
            except Refusal as err:
                proof = {"status": err.issue["status"], "errors": [err.issue]}
        else:
            proof = {"status": "UNKNOWN", "errors": [{
                "check": "candidate", "reason": candidate["reason"], "security_id": candidate.get("security_id"),
            }]}
        certified[name] = {
            "matrix_sha256": case.matrix_sha256,
            "labels": labels,
            "risky_active": risky_active,
            "proof": proof,
        }
        if proof["status"] != "CERTIFIED":
            for error in proof["errors"]:
                sid = error.get("security_id")
                issues.append({"key": (*account.key, sid) if sid else account.key, "case": name,
                               "status": proof["status"], **error})
    return proposed, certified, issues
