"""After all decisions, compare to the H/B portion of R20 and expose evidence per key."""
import argparse
import sys
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c
from prepare import pins, ROOT


def report(inputs, outputs):
    decisions, audit, cases = {}, [], []
    for key in c.GROUPS:
        group = "_".join(key)
        source, result = inputs/group, outputs/group
        rows = list(c.rows(result/"targets.csv", c.TARGET))
        proof = c.read_json(result/"proof.json")
        matrices = c.read_json(result/"matrices.json")
        positions = c.issue_map(c.rows(source/"holdings.csv", c.HOLDINGS), key)
        state, = c.rows(source/"state.csv", c.STATE)
        nav = Q(state["nav_usd"])
        modes = ["/".join(m) for m in c.MODES]
        c.same_keys(key, proof["checks"], modes, "output certificate")
        c.same_keys(key, (r["security_id"] for r in rows), positions, "output coordinate")
        for label in modes:
            interpolation, rep = label.split("/")
            s = proof["checks"][label]
            c.same_keys(key, s["positions"], positions, "mode coordinate")
            c.require(s["matrix_sha256"] == matrices[interpolation]["sha256"], key, "matrix link")
            cases.append(dict(model=key[0], signal=key[1], interpolation=interpolation, current=rep,
                              matrix_sha256=s["matrix_sha256"], scenarios=60, mass="1/60", rank=16,
                              dimension=s["dimension"], exits=len(proof["outside"]),
                              exit_turnover=s["exit_turnover"], turnover=s["turnover"],
                              fee_fraction=s["fee"], capital=s["capital"], min_G_lower=s["gross_min"],
                              lip_upper=s["lip_upper"], shift_upper=s["shift_upper"],
                              lambda_lower=s["total_multiplier"][0], h_lower=s["h"][0],
                              status="PASS", source=group+"/proof.json"))
        for r in rows:
            k = r["security_id"]
            coord = key+(k,)
            c.require((r["model"], r["signal"]) == key and coord not in decisions, coord, "target key")
            target, rule = Q(r["target_shares"]), r["rule_status"]
            c.require(rule in ("CELL", "HOLD") and target >= 0 and target.denominator == 1, coord, "target")
            decisions[coord] = r
            price = Q(positions[k]["mark_usd"])
            n = int(Q(positions[k]["held_shares"]))
            results = [proof["checks"][m]["positions"][k] for m in modes]
            lo = [Q(t["bounds"][0])*nav/price for t in results]
            hi = [Q(t["bounds"][1])*nav/price for t in results]
            lots = [a//1 for a in lo]
            c.require(all(a//1 == b//1 for a, b in zip(lo, hi)), coord, "mechanical ambiguity")
            margin = ""
            if rule == "HOLD":
                margin = min(Q(t["hold_margin"]) for t in results)
                c.require(margin > 0 and n == target == lo[0] == hi[0] == lo[2] == hi[2],
                          coord, "missing HOLD")
            else:
                c.require(target <= min(lo) <= max(hi) < target+1, coord, "wrong cell")
            audit.append(dict(**r, held=n, mark=price, nav=nav, face=results[0]["face"],
                              shares_lower=min(lo), shares_upper=max(hi), margin_min=margin,
                              sep_exact=lots[0], sep_binary=lots[1], once_exact=lots[2], once_binary=lots[3],
                              source=group+"/proof.json", status="PASS"))
    # Control data are not opened until every local output has been read and checked.
    spec = pins(reference=True)
    ref = {}
    for r in c.rows(ROOT/spec["check_only"], c.TARGET):
        if r["model"] not in c.MODELS:
            continue
        key = r["model"], r["signal"], r["security_id"]
        c.require(key not in ref, key, "duplicate reference")
        ref[key] = r
    c.same_keys((), decisions, ref, "reference key")
    for key, row in decisions.items():
        expected = ref[key]
        for field in ("rule_status", "target_shares"):
            parse = str if field == "rule_status" else Q
            c.require(parse(row[field]) == parse(expected[field]), key+(field,), "reference mismatch")
    count = sum(r["rule_status"] == "HOLD" for r in audit)
    c.require((len(audit), count, len(cases)) == (70, 4, 16), ("coverage",), "unexpected counts")
    return {"targets.csv": c.table(c.TARGET, decisions.values()),
            "lots.csv": c.table(list(audit[0]), audit),
            "systems.csv": c.table(list(cases[0]), cases)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    parser.add_argument("outputs", type=Path)
    args = parser.parse_args()
    try:
        files = report(args.inputs, args.outputs)
        for name, value in files.items():
            c.require((c.HERE/name).read_bytes() == value, (name,), "published table mismatch")
        print("PASS 70/70 (4 HOLD, 66 CELL), 16 certificates")
    except (ValueError, KeyError, OSError) as exc:
        print(getattr(exc, "body", str(exc)), file=sys.stderr)
        sys.exit(2)
