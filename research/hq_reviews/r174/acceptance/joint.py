"""Опись пяти серий и проверяемые различия конфигураций S01"""

from collections import Counter
import csv
from io import StringIO
from itertools import combinations
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r174 import feed
from r174.feed import require
from r174.results.astra import api as astra
from r174.results.sol_1 import api as sol_1
from r174.results.sol_2 import api as sol_2
from r174.results.sol_3 import api as sol_3
from r174.results.sol_4 import api as sol_4

MODULES = dict(astra=astra, sol_1=sol_1, sol_2=sol_2, sol_3=sol_3, sol_4=sol_4)


def read_parts(root):
    parts = {}
    for role, mod in MODULES.items():
        result = mod.collect(feed.sources(role, root))
        require(set(result) == {"events", "gaps", "finding"}, "Форма ответа")
        saved = json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )["result"]
        parts[role] = result["events"]
        require(
            result | {"budget": feed.budget({role: parts[role]})} == saved,
            "Источник не совпал",
        )
    return parts


def separation(who, records, axes):
    require(len(who) == len(set(who)), "Дубли")
    for left, right in combinations(who, 2):
        a, b = records[left]["spec"], records[right]["spec"]
        different = [f for f in axes if f in a and f in b and a[f] != b[f]]
        require(different, "Нет доказанного различия")
        k = different[0]
        yield left, right, k, a[k], b[k]


def grid(policies, rules, need, extra):
    require(
        type(need) is int and type(extra) is int and need >= 0 and extra >= 0, "Затраты"
    )
    if policies + need > 24 or rules + extra > 6:
        return "NO_SPACE"
    return "UNKNOWN"


def combine(parts):
    require(set(parts) == set(feed.ROLES), "Пропущена серия")
    b = feed.budget(parts)
    certain = {}
    for role, rows in parts.items():
        for r in rows:
            if r["scope"] == "IN" and r["status"] != "REPEAT":
                certain[role + "/" + r["unit"]] = r
    require(len(certain) == b["certain_units"], "Потерян старт")
    out = StringIO()
    table = csv.writer(out, lineterminator="\n")
    table.writerow(["budget", "first", "second", "axis", "left", "right"])
    for label, axes in (("policies", feed.AXES), ("rules", ("rule",))):
        names = b[label]["witness"]
        require(
            set(names) <= certain.keys() and len(names) == b[label]["lower"], "Выбор"
        )
        b[label]["pairs"] = 0
        for line in separation(names, certain, axes):
            table.writerow([label, *line])
            b[label]["pairs"] += 1
        b[label]["by_role"] = dict(
            sorted(Counter(n.split("/")[0] for n in names).items())
        )
    p, r = b["policies"]["lower"], b["rules"]["lower"]
    b["grid"] = {
        "new_5_new_rule": grid(p, r, 5, 1),
        "new_5_old_rule": grid(p, r, 5, 0),
        "reused_combinations_required_at_least": max(0, p + 5 - 24),
        "one_new_old_rule": grid(p, r, 1, 0),
        "admitted": False,
    }
    b["identified"] = {
        name: dict(event=row["event"], spec=row["spec"])
        for name, row in sorted(certain.items())
    }
    return {
        "joint.json": json.dumps(b, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        "pairs.csv": out.getvalue(),
    }


def broad(parts, report):
    """Отдельная чувствительность по определению полной политики в R140"""
    b = json.loads(report["joint.json"])
    subset = {key: b["identified"][key] for key in b["policies"]["witness"]}
    require(
        all(i["spec"].get("shares") == "whole" for i in subset.values()),
        "Единица позиции",
    )
    add = {}
    tail = {"r132_limit_" + i for i in "hbm"}
    base = {"r131_" + i for i in "hbme"}
    for row in parts["sol_4"]:
        key = row["unit"]
        if key not in base | tail or row["status"] == "REPEAT":
            continue
        require(
            key not in add
            and row["scope"] == "MAYBE"
            and row["status"] == "RUN"
            and row["spec"].get("shares") == "fractional",
            "Ветвь на долях",
        )
        add[key] = dict(
            event=row["event"],
            spec=dict(
                row["spec"], rank_law="bounded_05_95" if key in tail else "original"
            ),
        )
    require(set(add) == base | tail, "Охват ветвей")
    records = subset | {"sol_4/" + k: v for k, v in add.items()}
    text = StringIO()
    table = csv.writer(text, lineterminator="\n")
    table.writerow(["first", "second", "axis", "left", "right"])
    pairs = 0
    for line in separation(sorted(records), records, (*feed.AXES, "rank_law")):
        pairs += 1
        if line[0] not in subset or line[1] not in subset:
            table.writerow(line)
    without_equal = sum(i["spec"].get("method") != "equal" for i in records.values())
    result = dict(
        scope="R140_WIDE_CONDITIONAL",
        extra=add,
        lower=len(records),
        pairs=pairs,
        without_equal=without_equal,
        above_limit=max(0, len(records) - feed.LIMIT["policies"]),
        admitted=False,
    )
    return {
        "wide.json": json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        "extra_pairs.csv": text.getvalue(),
    }


def main():
    root = Path(sys.argv[1]) if len(sys.argv) == 2 else HERE.parents[3]
    parts = read_parts(root)
    files = combine(parts)
    files.update(broad(parts, files))
    for name, value in files.items():
        require(value.encode() == (HERE / "output" / name).read_bytes(), "Результат")
    print("MATCH - сводка и попарные свидетельства")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("STOP - не подтверждена опись") from None
