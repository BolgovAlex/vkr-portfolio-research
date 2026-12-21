"""Внешний контроль после фиксации результата, без поиска"""
import sys
from pathlib import Path
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import GROUPS, HERE, TARGET, HOLDINGS, STATE, digest, rows, read_json, require, encode, table

CONTROL = "c20c72d8f63755d1af5c7c6cd97ebd89a252a099fb73b500d3f7f0ac2d5a8425"
ARCHIVE = HERE.parents[2]/"r21/results/astra/targets.csv"


def index(data):
    result = {}
    for r in data:
        key = tuple(r[k] for k in TARGET[:3])
        require(key not in result, key, "duplicate")
        result[key] = (r["rule_status"], int(r["target_shares"]))
    return result


def compare(source, out):
    out.mkdir()
    kit = read_json(HERE/"inputs.json")
    for name, sha in kit["source_sha256"].items():
        require(digest((HERE.parents[4]/name).read_bytes()) == sha, (name,), "source SHA-256")
    require(digest(ARCHIVE.read_bytes()) == CONTROL, ("control",), "R21 SHA-256")
    expected = index(rows(ARCHIVE, TARGET))
    root = HERE/"first"
    actual = index(rows(root/"targets.csv", TARGET))
    separate = index(r for g in GROUPS for r in rows(root/"_".join(g)/"targets.csv", TARGET))
    require(len(expected) == 70 and expected.keys() == actual.keys() == separate.keys(),
            ("control",), "keys")
    systems, lots = [], []
    for model, day in GROUPS:
        group = model+"_"+day
        f = root/group
        nav = Q(next(rows(source/group/"state.csv", STATE))["nav_usd"])
        proofs = read_json(f/"proof.json")
        ids = read_json(f/"source.json")["ids"]
        for p, r in zip(proofs, read_json(f/"candidate.json"), strict=True):
            key = model, day, p["interp"], p["current"]
            levels = r["levels"]
            require([v["k"] for v in levels] == list(range(3, 23)), key, "levels")
            require(all(0 < v["checks"] <= 80 and len(v["trials"]) == v["checks"]-1
                        and all(0 < t <= 64 for t in v["trials"])
                        and 0 <= Q(v["decrement2"]) <= Q(1, 10**(v["k"]+8)) for v in levels),
                    key, "search limits")
            require((0 < len(r["residuals"]) <= 12 and Q(r["residuals"][-1]) <= Q(1, 10**55))
                    if p["dimension"] else not r["residuals"], key, "refinement")
            margins = [Q(t) for t in p["hold_margin"] if t is not None]
            window = p.get("dual_window", ["", ""])
            systems.append(dict(model=model, signal=day, interp=p["interp"], current=p["current"],
                                checks=sum(v["checks"] for v in levels), refine=len(r["residuals"]),
                                dimension=p["dimension"], caps=sum(v.startswith("cap") for v in p["face"]),
                                holds=len(margins), min_hold=min(margins, default=""), min_G=p["gross_min"],
                                L=p["lip_upper"], shift=p["shift_upper"], slack=p["inclusion_slack"],
                                lambda_left=window[0], lambda_right=window[1],
                                lambda_lower=p["lambda"][0], lambda_upper=p["lambda"][1],
                                fee_usd=nav*(1-Q(p["A"])), matrix_sha256=p["matrix_sha256"]))
        for row in rows(source/group/"holdings.csv", HOLDINGS):
            name = row["security_id"]
            key = model, day, name
            require(actual[key] == expected[key] == separate[key], key, "status or shares")
            rule, n = actual[key]
            if name in ids:
                i = ids.index(name)
                left = min(Q(p["x"][i][0]) for p in proofs)*nav/Q(row["mark_usd"])
                right = max(Q(p["x"][i][1]) for p in proofs)*nav/Q(row["mark_usd"])
                face = proofs[0]["face"][i]
            else:
                left = right = 0
                face = "exit"
            lots.append(dict(model=model, signal=day, security_id=name, held=int(row["held_shares"]),
                             face=face, lower=left, upper=right, rule_status=rule, target_shares=n,
                             r21_rule=expected[key][0], r21_target=expected[key][1]))
    require(index(lots) == expected and len(systems) == 16, ("comparison",), "coverage")
    for name, data in [("lots", lots), ("systems", systems)]:
        (out/(name+".csv")).write_bytes(table(list(data[0]), data))
    summary = dict(status="PASS", keys=len(actual), status_matches=len(actual),
                   quantity_matches=len(actual), holds=sum(v[0] == "HOLD" for v in actual.values()),
                   cell=sum(v[0] == "CELL" for v in actual.values()),
                   exits=sum(r["face"] == "exit" for r in lots), r21_sha256=CONTROL,
                   target_sha256=digest((root/"targets.csv").read_bytes()),
                   same_order=list(actual) == list(expected), source_hashes=len(kit["source_sha256"]))
    (out/"compare.json").write_bytes(encode(summary))
    print(summary)


if __name__ == "__main__":
    compare(*map(Path, sys.argv[1:]))
