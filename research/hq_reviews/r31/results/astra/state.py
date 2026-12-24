"""Журнал одной тестовой попытки. Смена снимка атомарна для BEGIN и END"""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile

from .contract import digest, encode, identity, journal, require


@contextmanager
def locked(directory):
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    require(not folder.is_symlink(), "attempt", "work symlink")
    with (folder / ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield folder


def save(path, data):
    raw = encode(data)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return digest(raw)


def remaining(n):
    return dict(decisions=72-n, kelly=192-4*(n-n//3), markowitz=96-4*(n//3))


def resume(folder, attempt_sha256, environment, prefix_sha256, slot, previous_sha256, report):
    key = identity(slot)
    require(journal._hash(attempt_sha256), key, "attempt SHA-256")
    path = folder / "state.json"
    header = dict(scope="SYNTHETIC", attempt_sha256=attempt_sha256)
    if path.exists():
        require(not path.is_symlink(), key, "state symlink")
        raw = path.read_bytes()
        state = json.loads(raw)
        require(encode(state) == raw, key, "noncanonical state")
        log, manifest = state["journal"], state["manifest"]
        events, commitments = log["events"], manifest["commitments"]
        if len(events) % 2:
            report["interrupted_slot"] = events[-1]["slot"]["slot"]
            # Для незакрытого BEGIN доверяем только ранее подтвержденному префиксу
            if len(events) > 1:
                del events[-1], commitments[-1]
                if digest(encode(state)) == prefix_sha256:
                    report["last_confirmed_date"] = events[-2]["slot"]["signal"]
                    report["last_confirmed_slot"] = events[-2]["slot"]["slot"]
            require(False, key, "unfinished BEGIN")
        require(digest(raw) == prefix_sha256, key, "prefix SHA-256")
        require(all(log[k] == manifest[k] == v for k,v in header.items())
                and state["scope"] == "TEST_ONLY" and state["authorization"] == "NOT_GRANTED",
                key, "attempt identity")
        require(len(events) == 2*len(commitments) == 2*len(state["results"]), key, "incomplete prefix")
        if events:
            require(events[-1]["status"] == "PASS", key, "closed after refusal")
            report["last_confirmed_date"] = events[-2]["slot"]["signal"]
            report["last_confirmed_slot"] = events[-2]["slot"]["slot"]
        require(log["environment"] == environment, key, "changed environment")
    else:
        require(prefix_sha256 is None, key, "missing prefix")
        state = dict(scope="TEST_ONLY", authorization="NOT_GRANTED", results=[],
                     journal=dict(header, environment=environment, events=[]),
                     manifest=dict(header, commitments=[]))
        events, commitments = state["journal"]["events"], state["manifest"]["commitments"]
    n = len(commitments)
    require(slot["slot"] == str(n+1), key, "repeated or out-of-order key")
    previous = None
    if slot["previous_slot"]:
        i = int(slot["previous_slot"])-1
        start, end = events[2*i:2*i+2]
        before = start["slot"]
        require((before["path"], before["model"], before["slot"]) ==
                (slot["path"], slot["model"], slot["previous_slot"]), key, "previous key")
        journal._end(end, start, key)
        previous = digest(encode(end))
        require(previous == commitments[i]["end_sha256"], key, "previous END")
    require(previous_sha256 == previous, key, "previous book or path")
    budget = remaining(n)
    require(budget["decisions"] > 0 and budget["markowitz" if slot["model"] == "M" else "kelly"] >= 4,
            key, "exhausted budget")
    return state, budget


def begin(folder, state, entry):
    pin = digest(encode(entry))
    state["journal"]["events"].append(entry)
    state["manifest"]["commitments"].append(dict(begin_sha256=pin))
    return pin, save(folder / "state.json", state)


def finish(folder, state, report):
    entry = state["journal"]["events"][-1]
    end = dict(event="END", begin_sha256=report["begin_sha256"], status=report["step_status"],
               reason=report["reason"], exit_code=report["exit_code"], cases=report["cases"],
               evidence_sha256=report.get("evidence_sha256"), targets_sha256=report.get("targets_sha256"))
    if end["status"] == "PASS":
        journal._end(end, entry, identity(entry["slot"]))
    state["journal"]["events"].append(end)
    report["end_sha256"] = digest(encode(end))
    state["manifest"]["commitments"][-1]["end_sha256"] = report["end_sha256"]
    state["results"].append(dict(report))
    return save(folder / "state.json", state)
