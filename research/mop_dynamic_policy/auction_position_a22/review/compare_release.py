"""Check candidate tables against the independent A22 reconstruction."""
import argparse
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inventory_probes as tests
import independent as ref


def indexed(rows, fields):
    return ref.index(rows, fields)


def key(row):
    return (row["year"], row["book"], row["security_id"], row["timing"], row["bp"])


def refkey(row):
    return str(row["year"]),row["book"],row["sid"],row["timing"],str(row["bps"])


def bounds(row, column):
    return tuple(Fraction(row[column + postfix]) if row[column + postfix] else None
                 for postfix in ("_lo", "_hi"))


def shortage(row):
    available = row["mb"]
    sales = (-min(0,row["size"][1]),-min(0,row["size"][0]))
    return max(0,sales[0]-max(available[1],0)), max(0,sales[1]-max(available[0],0))


def first_class(row):
    lo, hi = shortage(row)
    if lo and row["exact"]:
        return "exact"
    if lo:
        return "bounded_guaranteed"
    return "bounded_possible" if hi else None


def compare_tables(out, expected, witnesses, basis, coverage):
    files = {path.name: path.read_bytes() for path in out.iterdir()}
    receipt = json.loads(files.pop("receipt.json"))
    ref.must(receipt["inputs_sha256"] == ref.MANIFEST_SHA, "receipt manifest hash")
    ref.must(receipt["source_revisions"] == {"base":ref.BASE,"control":ref.CONTROL,"hq":ref.HQ}, "receipt commits")
    ref.must(receipt["artifacts_sha256"] == {p:sha256(content).hexdigest() for p,content in files.items()},
             "receipt output hashes")
    tables = {name: ref.csv_rows(value) for name,value in files.items()}
    row_map = {(key(row),row["execution"]):row for row in tables["rows.csv"]}
    ref.must(len(row_map)==len(tables["rows.csv"])==len(expected)==4724, "published row census")
    grouped = defaultdict(list)
    for r in expected:
        k = refkey(r)
        grouped[k].append(r)
        obs = row_map.pop((k,r["date"]))
        for column, wanted in (("conditional_quantity",r["size"]),("mechanical_before",r["mb"]),
                               ("mechanical_after",r["ma"]),("control_before",r["cb"]),("control_after",r["ca"]),
                               ("control_fill",r["control_fill"]),("sale_shortfall",shortage(r)),
                               ("mechanical_deficit",(max(0,-r["ma"][1]),max(0,-r["ma"][0])))):
            ref.must(bounds(obs,column) == wanted, (k,r["date"],column,bounds(obs,column),wanted))
        ref.must(obs["signal"] == r["signal"] and (obs["exact"]=="true")==r["exact"] and
                 (obs["gap_date"] or None) == r["gap"] and int(obs["signed_order"]) == r["signed_order"] and
                 int(obs["archived_fill"]) == r["archive_fill"] and
                 Fraction(obs["exact_prefix_min"])==r["exact_min"], (k,r["date"],"record fields"))
        if r["archive_fill"] > 0:
            ref.must((obs["settlement"],obs["delivery"])==(r["settled"],r["released"]), (k,r["date"],"delivery"))
    ref.must(not row_map, "uncompared row")
    chains = indexed(tables["chains.csv"], ("year","book","security_id","timing","bp"))
    observed_first = indexed(tables["first_violations.csv"], ("year","book","security_id","timing","bp","kind"))
    ref.must(set(chains)==set(grouped) and len(grouped)==1292, "published chain census")
    summaries = defaultdict(Counter)
    minimum_prefix = {}
    minimum_full = {}
    for k, sequence in grouped.items():
        obs = chains[k]
        last = sequence[-1]
        local_first = {}
        for row in sequence:
            name = first_class(row)
            if name:
                local_first.setdefault(name,row)
        for name, row in local_first.items():
            first = observed_first.pop((*k,name))
            ref.must(first["execution"] == row["date"] and bounds(first,"shortfall")==shortage(row) and
                     bounds(first,"residual")==row["ma"] and bounds(first,"control_fill")==row["control_fill"],
                     (k,name,"first"))
        ref.must((obs["status"]=="exact")==last["exact"] and (obs["first_gap_date"] or None)==last["gap"] and
                 Fraction(obs["exact_prefix_min"])==last["exact_min"] and
                 int(obs["rows"])==len(sequence) and int(obs["exact_rows"])==sum(r["exact"] for r in sequence) and
                 bounds(obs,"final_mechanical")==last["ma"] and bounds(obs,"final_control")==last["ca"],
                 (k,"chain"))
        for book in (k[1], "all_books"):
            group = k[0],book,k[3],k[4]
            agg = summaries[group]
            agg["submitted_rows"] += len(sequence)
            agg["chains"] += 1
            agg["exact_rows_before_stop"] += sum(r["exact"] for r in sequence)
            agg["fully_exact_chains"] += last["exact"]
            agg["chains_with_unknown"] += not last["exact"]
            agg["exact_first_violations"] += "exact" in local_first
            agg["fully_exact_chains_with_violation"] += last["exact"] and "exact" in local_first
            agg["guaranteed_violations_after_gap"] += "bounded_guaranteed" in local_first
            agg["possible_violations_after_gap"] += "bounded_possible" in local_first
            minimum_prefix[group] = min(last["exact_min"], minimum_prefix.get(group,0))
            if last["exact"]:
                minimum_full[group] = min(last["exact_min"], minimum_full.get(group,0))
    ref.must(not observed_first, "excess violations")
    for row in tables["summary.csv"]:
        k = row["year"],row["book"],row["timing"],row["bp"]
        ref.must(all(int(row[col])==value for col,value in summaries.pop(k).items()) and
                 Fraction(row["min_exact_prefix"])==minimum_prefix[k] and
                 (Fraction(row["min_fully_exact"]) if row["min_fully_exact"] else None)==minimum_full.get(k),
                 (k,"aggregate"))
    ref.must(not summaries, "missing aggregate")
    supports = {(True,True):"paired",(False,True):"execution_only",
                (True,False):"lag_only",(False,False):"neither"}
    by_order = {(r["year"],r["book"],r["sid"],r["date"],r["timing"]): r
                for r in expected if r["bps"] == 1}
    expected_support = defaultdict(Counter)
    for k,item in by_order.items():
        if k[-1] != "lag":
            continue
        execution = by_order[(*k[:-1],"execution")]
        presence = item["volume"] is not None, execution["volume"] is not None
        for book in (k[1],"all_books"):
            total = expected_support[str(k[0]),book]
            total["submitted_rows"] += 1
            total[supports[presence]] += 1
            total["archive_full" if item["archive_fill"] else "archive_no_fill"] += 1
    for row in tables["coverage.csv"]:
        k = row["year"],row["book"]
        total = expected_support.pop(k)
        ref.must(all(int(row[col]) == total[col] for col in row if col not in ("year","book")), (k,"coverage"))
    ref.must(not expected_support and sum(v["orders"] for v in coverage.values())==1181, "coverage subtotals")
    examples = defaultdict(list)
    for row in tables["examples.csv"]:
        k = key(row)
        examples[row["example"],k].append(row)
    for (name,k), rows in examples.items():
        seq = grouped[k]
        ref.must([r["execution"] for r in rows] == [r["date"] for r in seq], (k,"example key set"))
        ref.must(all(bounds(a,"mechanical_after")==b["ma"] for a,b in zip(rows,seq)), (k,"example inventory"))
        if name == "stable":
            ref.must(all(r["exact"] and not first_class(r) for r in seq) and any(r["size"][1]<0 for r in seq),
                     (k,"example is not a supported sale chain"))
        else:
            ref.must(name == "incomplete" and not seq[-1]["exact"] and seq[-1]["ma"][0]!=seq[-1]["ma"][1],
                     (k,"example must keep bounds after the gap"))
    ref.must(len(examples)==16, "examples coverage")
    count_bases = Counter()
    for row in tables["basis.csv"]:
        count_bases[int(row["year"])] += int(row["sessions"])
        ref.must(int(row["unconfirmed_basis_sessions"]) == int(row["quantity_change_sessions"]) == 0,
                 (key(row) if "timing" in row else row["security_id"],"basis"))
    ref.must(dict(count_bases)==basis, "basis coverage")
    ref.must([(r["ticker"],r["timing"],r["buy_date"],r["sale_date"],int(r["buy"]),int(r["sale"]),int(r["deficit"]))
              for r in tables["witnesses.csv"]] == [w[:-1] for w in witnesses], "published witness")
    print("CANDIDATE TABLES 4 724 rows, 1 292 chains, first violations, summary, coverage and basis")


def basis_probe(candidate):
    sys.path.insert(0, str(candidate))
    import basis_a22
    p = "2019-04-30", {"basis_failure": False, "share_factor_from_anchor": 1}
    ordinary = {"event_type": "dividends", "split_ratio": 1, "basis_failure": False}
    ref.must(basis_a22.basis_transition(p, ordinary, p, None, None)[0] == 1, "matched dividend")
    for event in ({**ordinary, "event_type": "spin_off"}, {**ordinary, "split_ratio": 2},
                  {**ordinary, "event_type": "splits"}):
        ref.must(basis_a22.basis_transition(p,event,p,None,None)[0] is None,
                 ("unproven event type or ratio accepted",event))
    print("PASS unproven corporate event and mismatched type/ratio stop basis")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    data = ref.authenticate(args.repo)
    sessions, chains = ref.rebuild_rows(data)
    checks = ref.verify_quantity_basis(data, sessions, chains)
    expected, _, coverage = ref.aggregate(chains)
    witnesses = ref.compare_witnesses(data, expected)
    compare_tables(args.candidate / "output", expected, witnesses, checks, coverage)
    tests.probe(tests.module(args.candidate / "inventory.py"))
    basis_probe(args.candidate)


if __name__ == "__main__":
    main()
