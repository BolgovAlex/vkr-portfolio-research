"""Статическая проверка пакетов и отдельно сверка уже зафиксированных исполнений"""

import csv
import gzip
import hashlib
import json
import sys
from collections import Counter, defaultdict
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
S = spec_from_file_location("decision", HERE / "decision.py")
d = module_from_spec(S)
S.loader.exec_module(d)
need = d.check
read = d.read
R = d.ROOT / "results"
PREVIOUS = d.ROOT.parent / "r105" / "acceptance" / "output"


def save(path, rows):
    with path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def index(rows, *names):
    result = {}
    for r in rows:
        k = (r["model"], int(r["step"]), *(r[n] for n in names))
        need(k not in result, "повтор " + str(k))
        result[k] = r
    return result


def compare(r, answer):
    for k, v in answer.items():
        need(
            r[k] == ("" if v is None else str(v)),
            f"{r.get('model', '')}/{r.get('step', '')}/{k}",
        )


def both(g):
    return min(g["s80"], g["s10"]) >= 0


def submit(dest):
    meta = index(read(d.INBOX / "packages.csv"))
    groups = defaultdict(list)
    for r in read(d.INBOX / "signals.csv"):
        groups[r["model"], int(r["step"])].append(r)
    need(
        set(meta) == set(groups) == {(k, t) for k in "HBM" for t in range(600)},
        "состав",
    )
    g = index(read(R / "astra/output/guarantees.csv"), "mode")
    cuts = index(read(R / "sol_1/output/prefixes.csv"), "mode")
    account = index(read(R / "sol_2/output/account.csv"), "case")
    records = []
    problems = {}
    for key, m in meta.items():
        p = d.problem(m, groups[key])
        problems[key] = p
        check_cash = d.position(p, {}, {})
        compare(
            m,
            dict(
                reserve=d.reserve(p), old80=check_cash["s80"], old10=check_cash["s10"]
            ),
        )
        for case, sides in (
            ("NONE", ()),
            ("SELL", (-1,)),
            ("BUY", (1,)),
            ("ALL", (1, -1)),
        ):
            fill = {
                k: r["sent"]
                for k, r in p["rows"].items()
                if r["sent"] and (1 if r["sent"] > 0 else -1) in sides
            }
            compare(account.pop((*key, case)), d.position(p, fill, d.prices(p, fill)))
        for mode in ("I", "II"):
            result = d.decide(p, mode)
            full = result["full"]
            cut = result["action"]
            compare(g.pop((*key, mode)), {k: full[k] for k in ("s80", "s10", "issue")})
            compare(
                cuts.pop((*key, mode)),
                {k: cut[k] for k in ("status", "keep", "released")},
            )
            cap = result["limit"] or {}
            fail = result["failure"] or {}
            # Весь ответ, включая разные свидетельства для 80% и 10%, до доступа к исходам
            witness = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
            records.append(
                dict(
                    model=key[0],
                    step=key[1],
                    mode=mode,
                    reserve=d.reserve(p),
                    status=cut["status"],
                    keep=cut["keep"],
                    released=cut["released"],
                    s80=full["s80"],
                    s10=full["s10"],
                    issue=full["issue"],
                    kept80=cap.get("s80"),
                    kept10=cap.get("s10"),
                    fail80=fail.get("s80"),
                    fail10=fail.get("s10"),
                    fail_issue=fail.get("issue"),
                    answer_sha256=hashlib.sha256(witness).hexdigest(),
                )
            )
    need(not g and not cuts and not account, "лишние решения")
    dest.mkdir()
    save(dest / "decisions.csv", records)
    return problems, records


if __name__ == "__main__":
    submit(Path(sys.argv[1]))
