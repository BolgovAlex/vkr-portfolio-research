"""Изолированная повторная проверка четырех свидетельств, без расчета количеств"""
import json
from pathlib import Path
import sys


class Invalid(ValueError):
    def __init__(self, reason, status="STOP"):
        self.status = status
        super().__init__(reason)


def check(test, reason, status="STOP"):
    if not test:
        raise Invalid(reason, status)


def unique(pairs):
    result = {}
    for k, v in pairs:
        check(k not in result, "duplicate JSON key")
        result[k] = v
    return result


def finite(_):
    raise Invalid("nonfinite JSON value")


def load(name):
    return json.loads((Path("proofs") / name).read_bytes(), object_pairs_hook=unique, parse_constant=finite)


def kelly(key, accepted):
    sys.path.insert(0, str(Path("code").resolve()))
    from common import MODES, encode
    from proof import certify
    from scenarios import load as problem_inputs, problem

    actual, ids, positions, nav, matrices, _ = problem_inputs(Path("input"))
    check(key == actual, "problem identity")
    candidates, proofs = load("candidate.json"), load("proof.json")
    for entries in (candidates, proofs):
        check(type(entries) is list, "certificate list")
        check(len(entries) >= 4, "incomplete representations", "UNKNOWN")
        check([(v["interp"], v["current"]) for v in entries] == list(MODES), "representation order")
    for mode, candidate, saved in zip(MODES, candidates, proofs, strict=True):
        matrix = matrices[mode[0]]
        check(candidate["matrix_sha256"] == saved["matrix_sha256"] == matrix["sha256"], "matrix mismatch")
        for field in ("face", "inverse", "center"):
            check(candidate[field] == saved[field], "inconsistent "+field)
        values, weights, exits = problem(ids, positions, nav, matrix["rows"], mode[1])
        check(encode(weights) == encode(saved["c"]) and encode(exits) == encode(saved["e"]),
              "current weights or exit turnover differ")
        fresh = certify(key+mode, ids, values, weights, exits, candidate, matrix["sha256"])
        check(encode(fresh) == encode(saved), "certificate mismatch")
        accepted.append("/".join(mode))


def markowitz(key, seal, accepted):
    sys.path.insert(0, str(Path.cwd()))
    import worker
    account, cases, _ = worker.admit(worker.seal_for(seal)["packet"])
    from verify import check_case

    document = load("certificates.json")
    check(key == account.key == (document["model"], document["signal"]), "problem identity")
    check(document["status"] == "PASS" and document["issues"] == [], "certificate status",
          "UNKNOWN" if document["status"] == "UNKNOWN" else "STOP")
    records = document["cases"]
    check(type(records) is dict and records.keys() <= cases.keys(), "unexpected representation")
    for name, case in cases.items():
        check(name in records, "missing representation", "UNKNOWN")
        check_case(case, records[name])
        accepted.append(name)


def main():
    m, signal, seal = sys.argv[1:]
    accepted = []
    try:
        if m == "M":
            markowitz((m, signal), seal, accepted)
        else:
            kelly((m, signal), accepted)
        check(len(accepted) == 4, "certificate count")
        result = dict(status="PASS", reason="")
    except (ValueError, KeyError, TypeError, ArithmeticError, IndexError, AttributeError, OSError) as exc:
        issue = getattr(exc, "body", getattr(exc, "issue", {}))
        default = "UNKNOWN" if isinstance(exc, (KeyError, FileNotFoundError)) else "STOP"
        result = dict(status=issue.get("status", getattr(exc, "status", default)),
                      reason=issue.get("reason", exc.strerror if isinstance(exc, OSError) else str(exc)))
    print(json.dumps(dict(result, accepted=accepted), ensure_ascii=False))


if __name__ == "__main__":
    main()
