"""Искусственные записи, без портфеля, решений, заявок и процесса поиска"""
from copy import deepcopy
import json

from .contract import Calendar, coordinator, digest, encode, identity, require
from .journal import JournalRefusal, verify_journal


def synthetic(root):
    calendar, catalog = Calendar(root), coordinator.intake.Catalog(root)
    attempt = digest(b"synthetic R30 only")
    doc = dict(scope="SYNTHETIC", attempt_sha256=attempt, environment=coordinator.environment(root), events=[])
    manifest = dict(scope=doc["scope"], attempt_sha256=attempt, commitments=[])
    previous = {}
    for i, slot in enumerate(calendar.slots):
        m, t = slot["model"], slot["signal"]
        book = slot["path"], m
        lock = json.loads(catalog.forecast(m, t).lock)
        for file in ("state.csv", "holdings.csv", "marks.csv"):
            lock["hashes"][file] = digest(encode(["synthetic", i, file]))
        raw = coordinator.intake.encode(dict(model=m, signal=t, hashes=lock["hashes"], complete=True))
        inputs = dict(ledger_sha256=digest(raw), bound_sha256=digest(raw),
                      packet_lock_sha256=digest(coordinator.intake.encode(lock)), hashes=lock["hashes"],
                      matrices={k: v["matrix_sha256"] for k, v in lock["matrices"].items()})
        before = dict(decisions=72-i, kelly=192-4*(i-i//3), markowitz=96-4*(i//3))
        begin = dict(event="BEGIN", slot=slot, mode="OWN", inputs=inputs, remaining=before,
                     previous_sha256=previous.get(book))
        end = dict(event="END", begin_sha256=digest(encode(begin)), status="PASS", reason="", exit_code=0,
                   cases=["separate/exact", "separate/binary64", "once/exact", "once/binary64"],
                   evidence_sha256=digest(encode(["evidence", i])), targets_sha256=digest(encode(["targets", i])))
        previous[book] = digest(encode(end))
        doc["events"].extend((begin, end))
        manifest["commitments"].append(dict(begin_sha256=end["begin_sha256"], end_sha256=previous[book]))
    return doc, manifest


def tests(root):
    original, pins = synthetic(root)
    results = []

    def case(name, change=None, expected="STOP", reason="", prefix=0, *, pin_error=False):
        doc = deepcopy(original)
        if change:
            change(doc["events"])
        if name == "threads":
            doc["environment"]["threads"]["OMP_NUM_THREADS"] = "2"
        if name == "attempt":
            doc["attempt_sha256"] = digest(b"retry")
        body = encode(doc)
        sha = digest(body)
        try:
            result = verify_journal(root, body, "0"*64 if pin_error else sha,
                                    expected=encode(pins), expected_sha256=digest(encode(pins)))
        except JournalRefusal as exc:
            last = identity(original["events"][2*(prefix-1)]["slot"]) if prefix else None
            require(exc.status == expected and exc.accepted == prefix and exc.last_accepted == last
                    and reason in exc.reason, name, str(exc))
            observed, action, detail, key = exc.status, exc.action, exc.reason, exc.key
        else:
            require(expected == "PASS" and result["structure"] == "PASS" and result["accepted"] == 72
                    and result["authorization"] == "NOT_GRANTED", name, "unexpected journal acceptance")
            observed, action, detail, key, last = "PASS", "FINISH", "", (), result["last_accepted"]
        results.append(dict(case=name, scope="SYNTHETIC", expected=expected, observed=observed, action=action,
                            key="/".join(key), reason=detail, accepted=prefix, last_accepted="/".join(last or ()),
                            authorization="NOT_GRANTED", test_status="PASS"))

    case("structure", expected="PASS", prefix=72)
    case("bad_pin", reason="external", pin_error=True)
    case("threads", reason="runtime")
    case("attempt", reason="attempt")
    case("repeat", lambda e: e.insert(2, e[0]), reason="repeat", prefix=1)
    case("missing_begin", lambda e: e.pop(2), reason="expected BEGIN", prefix=1)
    case("gap", lambda e: e.__delitem__(slice(2, 4)), reason="order", prefix=1)
    case("wrong_path", lambda e: e[72].update(slot=e[0]["slot"]), reason="path", prefix=36)
    case("cross_path_previous", lambda e: e[78].update(previous_sha256=digest(encode(e[1]))),
         reason="previous", prefix=39)
    case("wrong_budget", lambda e: e[4]["remaining"].update(kelly=192), reason="budget", prefix=2)
    case("matrix", lambda e: e[4]["inputs"]["matrices"].update(once="a"*64), reason="matrices", prefix=2)
    case("changed_input", lambda e: e[6]["inputs"]["hashes"].update({"state.csv": "b"*64}),
         reason="inventory", prefix=3)
    case("changed_lock", lambda e: e[0]["inputs"].update(packet_lock_sha256="b"*64), reason="description")
    case("wrong_begin", lambda e: e[3].update(begin_sha256=e[1]["begin_sha256"]), reason="binding", prefix=1)
    case("repeated_search", lambda e: e[3]["cases"].append("once/exact"), reason="four", prefix=1)
    case("failed_process", lambda e: e[5].update(exit_code=1), reason="exit code", prefix=2)
    case("changed_result", lambda e: e[3].update(evidence_sha256="b"*64), reason="output", prefix=1)
    case("first_stop", lambda e: e[7].update(status="STOP", reason="input refusal"), reason="input refusal", prefix=3)
    case("first_unknown", lambda e: e[5].update(status="UNKNOWN", reason="no proof"), "UNKNOWN", "no proof", 2)
    case("truncated", lambda e: e.__delitem__(slice(3, None)), "UNKNOWN", "missing END", 1)
    case("restart", lambda e: e.extend(e[:2]), reason="extra attempt", prefix=72)
    return results
