"""Один вызов R22 в отдельном процессе. Опись приходит отдельно от файлов"""
import csv
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import struct
import sys

INPUT = Path("input")
MODES = ("separate","once")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def validate(lock):
    m, t = lock["model"], lock["signal"]
    method = {"H":"history","B":"boosted_market","M":"history"}[m]
    check(date.fromisoformat(t) < date.fromisoformat(lock["execution"]), "session")
    check(set(lock["hashes"]) == {p.name for p in INPUT.iterdir()}, "input coverage")
    for name, expected in lock["hashes"].items():
        file = INPUT/name
        check(file.is_file() and not file.is_symlink() and sha(file.read_bytes()) == expected, name+" SHA-256")
    doc = json.loads((INPUT/"forecast.json").read_bytes())
    ids = lock["ids"]
    check(doc["signal"] == t and doc["ids"] == ids and len(ids) == len(set(ids)) == 16, "signal or order")
    check(list(doc["forecasts"]) == [method] and doc["weight"] == "1/60", "method or weight")
    start, last = doc["training_dates"]
    end = doc["last_train_exit"]
    spans, ranks = doc["intervals"], doc["ranks"]
    check(start < last < end < t and len(spans) == len(ranks) == 60 and
          (spans[0][0], spans[-1][0], spans[-1][2]) == (start, last, end), "training cutoff")
    for i, (origin, entry, exit_day) in enumerate(spans):
        check(origin < entry < exit_day < t and (not i or (spans[i-1][0] < origin and spans[i-1][2] == entry)),
              f"interval {i+1}")
    check(all(len(row) == 16 for row in ranks) and
          all(sorted(col) == [(k+.5)/60 for k in range(60)] for col in zip(*ranks)), "rank grid")
    check(all(q[0] >= -1 for q in doc["forecasts"][method]), "lower quantile")
    return doc


def compare(mode, expected, rows, ids):
    file = Path(mode+".csv")
    check(sha(file.read_bytes()) == expected["file_sha256"], mode+" file SHA-256")
    with file.open(encoding="utf-8",newline="") as stream:
        header, *values = csv.reader(stream,strict=True)
    check(header == ids and len(values) == 60 and all(len(r) == 16 for r in values), mode+" file order")
    binary = struct.pack("<960d", *(float(x) for r in values for x in r))
    check(all(math.isfinite(x) and x >= -1 for r in rows for x in r), mode+" values")
    check(sha(binary) == expected["matrix_sha256"] and
          binary == struct.pack("<960d", *(x for r in rows for x in r)), mode+" binary64 mismatch")
    return sha(binary)


def consume(lock):
    m, t = lock["model"], lock["signal"]
    doc = validate(lock)
    state = "state.csv" in lock["hashes"]
    proof = Path("evidence").is_dir()
    role = "sol_1" if m == "M" else "astra"
    code = Path("research/hq_reviews/r22/results",role).resolve()
    sys.path.insert(0,str(code))
    if m == "M":
        from proof import r21
        names, matrices = r21.build(doc,t,lock["ids"])
        check(list(names) == lock["ids"], "M order")
    else:
        # Только в этом процессе. Начальная проверка капитала остается на 31.12.2019
        import common
        common.DAYS = tuple(dict.fromkeys(("2019-12-31", t)))
        common.NEXT = {t:lock["execution"]}
        import scenarios
        result = scenarios.matrices((m,t),doc)
        matrices = {mode:result[mode]["rows"] for mode in MODES}
    hashes = {mode:compare(mode,lock["matrices"][mode], matrices[mode],lock["ids"]) for mode in MODES}
    n = 0
    if state:
        if m == "M":
            with (INPUT/"marks.csv").open(newline="",encoding="utf-8") as stream:
                for r in csv.DictReader(stream, strict=True):
                    check(r.get("next_session",lock["execution"]) == lock["execution"], "M next_session")
            account = r21.load_account(INPUT)
            check(account.key == (m,t) and list(account.active) == lock["ids"], "M book or order")
            check(t != "2019-12-31" or (account.nav == 100000 and not any(account.held.values())),
                  "initial M")
            n = len(account.held)
        else:
            kit = {f"{m}_{t}/"+name:value for name,value in lock["hashes"].items()}
            (code/"inputs.json").write_text(json.dumps({"kit_sha256":kit}),encoding="utf-8")
            key, ids, positions, _, checked, actual = scenarios.load(INPUT)
            check(key == (m,t) and ids == lock["ids"] and actual == lock["hashes"] and
                  all(checked[k]["sha256"] == hashes[k] for k in MODES), "Kelly input")
            n = len(positions)
    if proof:
        check(state and t in ("2019-12-31","2020-01-31"), "proof scope")
        from verify import verify
        answer = verify(INPUT,Path("evidence"))
        check((answer[1] if m == "M" else answer) == n, "proof coverage")
    return dict(model=m,signal=t,matrices=hashes,positions=n,certificates=4 if proof else 0)


if __name__ == "__main__":
    try:
        print(json.dumps(consume(json.load(sys.stdin)),sort_keys=True))
    except (ValueError, KeyError, OSError, TypeError, ArithmeticError, csv.Error, IndexError) as err:
        details = getattr(err,"issue",getattr(err,"body",{}))
        status = details.get("status", "UNKNOWN" if isinstance(err,(KeyError,FileNotFoundError)) else "STOP")
        print(err)
        sys.exit(3 if status=="UNKNOWN" else 2)
