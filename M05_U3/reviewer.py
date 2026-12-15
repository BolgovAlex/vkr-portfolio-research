"""Independent U3 check from archived atoms. Run python -B M05_U3/reviewer.py."""
import csv
import gzip
import io
import json
import subprocess
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from hashlib import sha1, sha256
from itertools import combinations, pairwise, product
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MANIFEST = "b286bea32fb47196a84be9c80ddb4ecbe02a5b3e7742d8edc8a047dee91f6c1e"
PLAN = "4a324716fa261f90d6395344c14f7663a72ec35e99d87d4442ccae953e5c1e74"
BASE = "f434111fe22c259a61ba0f2f3e01042a452af96c"
T1 = "71870ae072f8fef4ba9203a6400d6c0b6693902b"
TREES = {
    BASE: "base", T1: "t1",
    "77dbd56d1c421006c0354d3fedf044d20d549757": "ctrl",
    "f0a92a1a4d801b5cc19794c49a94156f731ea353": "hq",
    "d19fc5ac9bfb121df86186a9f8f06ae9e5bc984c": None,
    "b00c3833f540b2b4871ebe9b89a6e3ee0a4a8af0": None,
}
CAPS = "research/algorithm_growth/annual_joint_caps/"
REC = "research/algorithm_growth/m05_t1_r10/evidence/"
A, B, C = DAYS = ("2017-03-31", "2018-04-30", "2020-12-31")
K, M = METHODS = ("kelly", "markowitz")
PAIRS = {"series": ["pair_12", "pair_34"], "separated": ["pair_13", "pair_24"]}
REGIME = (F(1, 9), F(4, 9), F(4, 9))
EPS = F(1, 100)
DSTAR = F("2303.957476")
stats = Counter()


def digest(b):
    return sha256(b).hexdigest()


def validate_inputs():
    raw = (HERE / "inputs.json").read_bytes()
    assert digest(raw) == MANIFEST and digest((HERE / "PROTOCOL.md").read_bytes()) == PLAN
    manifest = json.loads(raw)
    assert len(manifest) == 16 and {r["revision"] for r in manifest} == set(TREES)
    data = {}
    for item in manifest:
        path, rev = item["path"], item["revision"]
        folder = TREES[rev]
        source = ROOT.parent / folder / path if folder else ROOT / path
        if source.is_file():
            b = source.read_bytes()
        elif (ROOT / path).is_file() and digest(b := (ROOT / path).read_bytes()) == item["sha256"]:
            pass
        else:
            b = subprocess.check_output(["git", "show", rev + ":" + path], cwd=ROOT)
        assert path not in data and digest(b) == item["sha256"], (rev, path)
        assert sha1(b"blob %d\0" % len(b) + b).hexdigest() == item["blob"], path
        data[path] = b
    shared = [r for r in json.loads(data["M05_U2/inputs.json"]) if r["path"] in data]
    assert len(shared) == 5 and all(r in manifest for r in shared)
    print("PASS protocol, manifest, 16 SHA256 + Git blobs, U2 links")
    return data


class Record(NamedTuple):
    trace: str
    loss: F
    equity: F
    fees: F

    @property
    def slack(self):
        return 10000 - self.loss - F(26, 125) * self.equity


def archive(data):
    main = json.loads(data[CAPS + "protocol.json"])
    trans = json.loads(data[CAPS + "transfer/protocol.json"])
    assert trans["base_protocol_sha256"] == digest(data[CAPS + "protocol.json"])
    assert trans["anchor_paths_sha256"] == digest(data[CAPS + "paths.json.gz"])
    assert main["origin"] == C and main["initial_usd"] == 100000 and main["families"] == PAIRS
    assert main["profiles"]["conservative"] == dict(confidence="99/100", loss_limit_usd=10000)
    assert set(main["methods"]) == set(METHODS) and 20 in main["ceiling_percent"]
    assert set(trans["calendars"]) == {A, B} and trans["profiles"] == ["conservative"]
    ends = {day: rule["terminal"] for day, rule in trans["calendars"].items()}
    ends[C] = main["terminal"]
    windows = json.loads(gzip.decompress(data[CAPS + "transfer/paths.json.gz"]), parse_float=F)
    assert set(windows) == {A, B}
    windows[C] = json.loads(gzip.decompress(data[CAPS + "paths.json.gz"]), parse_float=F)
    records = {}
    seen = {}
    for day, batches in windows.items():
        assert sorted(b["mode"] for b in batches) == [0, 1, 2]
        assert len({b["protocol_sha256"] for b in batches}) == 1
        for batch in batches:
            i = batch["mode"]
            assert min(batch["scheduled_exec"]) == day and F(batch["market"]["weight"]) == REGIME[i]
            if day == C:
                assert batch["protocol_sha256"] == trans["base_protocol_sha256"]
            for method in METHODS:
                rows = batch["results"][f"conservative/{method}/20"]
                assert set(rows) == set(main["access"]) == {"base", *PAIRS["series"], *PAIRS["separated"]}
                for access, row in rows.items():
                    key = f"{day}/{i}/{method}/{access}"
                    assert row["complete"] is True and row["stop"] is None and row["last_mark"] == ends[day]
                    r = Record(row["trace_sha256"], F(row["loss_usd"]),
                               F(row["retained_equity_usd"]), F(row["fees_usd"]))
                    assert len(bytes.fromhex(r.trace)) == 32 and r.equity >= 0
                    assert F(row["nav_usd"]) + r.loss == 100000
                    assert seen.setdefault(r.trace, (r, method)) == (r, method), key
                    records[key] = r
    u2 = list(csv.DictReader(io.StringIO(data["M05_U2/classification.csv"].decode())))
    assert len(records) == len(u2) == len({row["key"] for row in u2}) == 90
    for row in u2:
        r = records[row["key"]]
        assert r == Record(row["trace_sha256"], F(row["L"]), F(row["E"]), F(row["C"]))
        assert F(row["nav"]) == 100000 - r.loss and F(row["t"]) == r.slack
        assert row["actual"] == "UNKNOWN"
    assert min(r.slack for r in records.values()) == F("590.659979")
    return records


def verify_rights(data, records):
    pins, result, check = [json.loads(data[REC + name + ".json"])
                           for name in ("inputs", "results", "independent-review")]
    assert pins["base_revision"] == BASE and pins["adapter_revision"] == check["reviewed_revision"]
    for path in data:
        if path.startswith(CAPS):
            assert digest(data[path]) == pins["locked_inputs_sha256"][path[len(CAPS):]]
    assert result["independent_review_sha256"] == digest(data[REC + "independent-review.json"])
    assert pins["independent_review_code_sha256"] == check["review_script_sha256"]
    assert result["status"] == check["status"] == "VERIFIED"
    assert result["period"] == check["window"] == [pins["first"], pins["last"]] == [B, "2019-05-01"]
    assert result["profile"] == "conservative" and result["mode"] == 0 and result["equity_cap"] == 20
    assert (F(result["base_equity_haircut"]), F(result["error_on_equity"])) == (F(1, 5), EPS)
    names = {"kelly-pair_24", "kelly-pair_34", "markowitz-pair_24"}
    assert names == set(check["books"]) == set(result["replayed_books"])
    assert len(result["results"]) == check["canonical_trace_pins_verified"] == 3
    fixed = set()
    for book in result["results"]:
        title = book["book"]
        review = check["books"][title]
        r = records[B + "/0/" + title.replace("-", "/")]
        assert book["terminal"] == pins["last"]
        assert r.trace == book["trace_sha256"] == review["trace_sha256"]
        assert book["witness_sha256"] == review["witness_sha256"]
        assert 0 == review["claims_open"] == book["open_claims"]
        assert 0 == F(review["rights"]) == F(book["dividend_receivables_usd"])
        assert F(book["unsettled_sales_usd"]) == F(review["unsettled_sales"]) == 0
        assert F(book["settled_cash_usd"]) == F(review["cash"]) == 100000 - r.loss - r.equity
        assert F(book["marked_positions_usd"]) == F(review["equity"]) == r.equity
        assert F(book["fees_usd"]) == F(review["fees"]) == r.fees
        assert F(book["nav_usd"]) == F(review["nav"]) == 100000 - r.loss
        assert F(book["loss_after_writeoff_usd"]) == F(book["loss_before_writeoff_usd"]) == 10000 - r.slack
        assert F(book["slack_usd"]) == F(review["margin_after_writeoff"]) == r.slack
        fixed.add(r.trace)
    hashes = [{r.trace for k, r in records.items() if f"/{m}/" in k} for m in METHODS]
    assert hashes[0].isdisjoint(hashes[1]) and list(map(len, hashes)) == [45, 40]
    unknown = [r for r in records.values() if r.trace not in fixed]
    assert len(fixed) == 3 and len(unknown) == 87 and len({r.trace for r in unknown}) == 82
    assert min(r.slack for r in unknown) == DSTAR
    print("PASS 90 keys, 45 K + 40 M disjoint hashes, T1=3, unknown=87 keys / 82 hashes")
    return fixed


def points_and_gaps(knots):
    xs = sorted(knots)
    return sorted(knots | {(x + y) / 2 for x, y in pairwise(xs)})


def masses(q):
    return [w * a for w in REGIME for a in (1 - q, q / 2, q / 2)]


def thresholds():
    # Allow every subset as the set of losses *strictly above* a test loss.
    # This includes supersets of the breakpoints possible in any actual order.
    cuts = {F(0), F(1)}
    for mask in product((False, True), repeat=9):
        x, y = (sum((w for take, w in zip(mask, masses(q)) if take), F(0)) for q in (F(0), F(1)))
        if x != y and 0 <= (root := (EPS - x) / (y - x)) <= 1:
            cuts.add(root)
    assert len(cuts) == 21
    return cuts


def var(losses, weights):
    # Direct CDF, preserving the mass of repeated keys and ties.
    law = defaultdict(F)
    for value, w in zip(losses, weights, strict=True):
        assert w >= 0
        if w:
            if value in law:
                stats["tied_atoms"] += 1
            law[value] += w
        else:
            stats["zero_weights"] += 1
    assert sum(law.values()) == 1
    stats["cdfs"] += 1
    cumulative = F(0)
    for value, w in sorted(law.items()):
        cumulative += w
        if cumulative >= 1 - EPS:
            assert cumulative - w < 1 - EPS
            if cumulative == 1 - EPS:
                stats["exact_tail"] += 1
            return value
    raise AssertionError("incomplete distribution")


def signs(low, high):
    assert low <= high
    if low > 0 or high < 0:
        return "+" if low > 0 else "-"
    if low < 0 < high:
        return "+-"
    return "0" if low == high else ("+0" if high else "-0")


def mixed(x, y, t):
    return x + (y - x) * t


def interpolate(band, d):
    for (a, *left), (b, *right) in pairwise(band):
        if a <= d <= b:
            return tuple(mixed(x, y, (d - a) / (b - a)) for x, y in zip(left, right))
    raise AssertionError(d)


def load_tables():
    raw = (HERE / "ranges.csv").read_bytes()
    curves = (HERE / "bands.json").read_bytes()
    print("ranges.csv", digest(raw))
    print("bands.json", digest(curves))
    source = csv.DictReader(io.StringIO(raw.decode()))
    assert source.fieldnames == ("day family D left right brackets q low high sign delta_low "
                                 "delta_high K_low M_low K_high M_high zero_t loose_low loose_high").split()
    tables = defaultdict(list)
    for row, nodes in zip(source, json.loads(curves, parse_float=F), strict=True):
        for key in row.keys() - {"day", "family", "brackets", "sign"}:
            row[key] = None if key == "zero_t" and row[key] == "" else F(row[key])
        assert row["brackets"] in {"[]", "(]", "[)", "()"}
        assert 0 <= row["left"] <= row["right"] <= 1 and covers(row, row["q"])
        assert abs(row["delta_low"]) <= EPS and abs(row["delta_high"]) <= EPS
        band = [tuple(map(F, node)) for node in nodes]
        assert all(len(node) == 5 for node in band)
        assert band[0][0] == -EPS and band[-1][0] == EPS
        assert all(a[0] < b[0] for a, b in pairwise(band))
        tables[row["day"], row["family"], row["D"]].append((row, band))
    assert set(tables) == set(product(DAYS, PAIRS, (F(0), DSTAR)))
    return tables


def covers(row, q):
    left, right = row["brackets"]
    return ((q > row["left"] or q == row["left"] and left == "[") and
            (q < row["right"] or q == row["right"] and right == "]"))


def losses(book, d, rights):
    return [r.loss + (1 + 4 * d) * r.equity / 5 + rights[r.trace] for r in book]


def delta_knots(books, corners):
    # Include inter-method and inter-corner intersections, even if neither
    # affects the rank within one book. Equal lines stay tied everywhere.
    lines = set()
    for book, rights in product(books, corners):
        lines.update(zip(losses(book, F(0), rights), (4 * r.equity / 5 for r in book)))
    knots = {-EPS, F(0), EPS}
    for (b, u), (a, v) in combinations(lines, 2):
        if u != v and abs(d := (a - b) / (u - v)) <= EPS:
            knots.add(d)
    stats["inner_crossings"] += len(knots) - 3
    return knots


def verify_slice(books, corners, row, band, q, dgrid):
    weights = masses(q)
    values = {}
    for d in dgrid:
        result = tuple(var(losses(book, d, rights), weights) for rights in corners for book in books)
        assert result == interpolate(band, d), (q, d, result)
        kl, ml, kh, mh = result
        assert kl <= kh and ml >= mh
        values[d] = result
    low = min(kl - ml for kl, ml, _, _ in values.values())
    high = max(kh - mh for _, _, kh, mh in values.values())
    lanes = list(zip(*values.values()))
    loose = (min(lanes[0]) - max(lanes[1]), max(lanes[2]) - min(lanes[3]))
    assert (low, high, signs(low, high)) == (row["low"], row["high"], row["sign"])
    assert loose == (row["loose_low"], row["loose_high"])
    assert loose[0] <= low <= high <= loose[1]
    if signs(*loose) != row["sign"]:
        stats["archive_sign_changes"] += 1

    dl, dh = row["delta_low"], row["delta_high"]
    kl, ml = values[dl][:2]
    kh, mh = values[dh][2:]
    assert (kl, ml, kh, mh) == tuple(row[k] for k in ("K_low", "M_low", "K_high", "M_high"))
    assert kl - ml == low and kh - mh == high
    stats["extrema"] += 2
    t = row["zero_t"]
    assert (t is not None) == (low <= 0 <= high)
    if t is not None:
        assert 0 <= t <= 1
        rights = {h: mixed(x, corners[1][h], t) for h, x in corners[0].items()}
        vk, vm = (var(losses(book, mixed(dl, dh, t), rights), weights) for book in books)
        assert vk == vm, (q, t, vk, vm)
        stats["zero_witnesses"] += 1
    return low, high, values


def union(parts):
    merged = []
    for lo, hi in sorted(set(parts)):
        if not merged or lo > merged[-1][1]:
            merged.append((lo, hi))
        else:
            merged[-1] = merged[-1][0], max(hi, merged[-1][1])
    return merged


def verify_group(key, rows, records, fixed, cuts):
    day, family, cap = key
    books = [[records[f"{day}/{i}/{method}/{access}"]
              for i in range(3) for access in ["base", *PAIRS[family]]] for method in METHODS]
    # One coordinate per hash, assigned across the entire archive.
    corners = [{r.trace: cap if k.split("/")[2] == raised and r.trace not in fixed else F(0)
                for k, r in records.items()} for raised in (M, K)]
    knots = delta_knots(books, corners)
    qcuts = cuts | {r[k] for r, _ in rows for k in ("left", "right")}
    grid = points_and_gaps(knots | {n[0] for _, band in rows for n in band} |
                           {r[k] for r, _ in rows for k in ("delta_low", "delta_high")})
    samples = set(points_and_gaps(qcuts)) | {r["q"] for r, _ in rows} | {F(1, 2)}
    intervals = []
    for q in sorted(samples):
        choices = [(r, b) for r, b in rows if covers(r, q)]
        assert len(choices) == 1, (key, q, len(choices))
        row, band = choices[0]
        lo, hi, values = verify_slice(books, corners, row, band, q, grid)
        intervals.append((lo, hi))
        if key == (B, "separated", DSTAR):
            if q <= F(9, 50):
                assert lo < 0 < hi
            elif q < F(91, 100):
                assert (lo, hi) == (F("989.632953"), F("1956.552977"))
                assert values[EPS][0] - values[EPS][1] == F("1040.529113")
                assert values[-EPS][2] - values[-EPS][3] == F("1901.394577")
            else:
                assert (lo, hi) == (F("1231.834506"), F("1423.316111"))
    stats["q_checks"] += len(samples)
    stats["q_delta_checks"] += len(samples) * len(grid)
    stats["rows"] += len(rows)
    stats["nodes"] += sum(len(b) for _, b in rows)
    if key == (B, "separated", F(0)):
        v = [losses(book, F(0), corners[0]) for book in books]
        k1, m1 = (var(x, masses(F(9, 50))) for x in v)
        k2, m2 = (var(x, masses(F(1, 2))) for x in v)
        assert k1 - m1 > 0 and k2 - m2 > 0 and k1 - m2 < 0
        print("B separated D=0 d=0 matched vs mismatched q:", k1 - m1, k2 - m2, k1 - m2)
    return union(intervals)


def controls():
    assert var([0, 0, 1, 2], [F(1, 2), F(49, 100), EPS, F(0)]) == 0
    assert var([0, 1], [F(989, 1000), F(11, 1000)]) == 1
    # Equal exposure, one atom per policy. Common prices give a constant
    # difference, pricing each policy separately would create negative values.
    k, m = ([Record(h, F(base), F(100), F(0))] for h, base in ((K, 1), (M, 0)))
    vk, vm = ([var(losses(book, d, {K: F(0), M: F(0)}), [F(1)]) for d in (-EPS, EPS)]
              for book in (k, m))
    assert vk[0] - vm[0] == vk[1] - vm[1] == 1
    assert (vk[0] - vm[1], vk[1] - vm[0]) == (F(-3, 5), F(13, 5))
    print("PASS synthetic equal exposure: matched [1,1], mismatched [-3/5,13/5]")
    stats.clear()


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    print(sys.implementation.name, sys.version.split()[0])
    data = validate_inputs()
    records = archive(data)
    fixed = verify_rights(data, records)
    controls()
    cuts = thresholds()
    print("512 subsets, q cuts:", " ".join(map(str, sorted(cuts))))
    tables = load_tables()
    raw = (HERE / "unions.json").read_bytes()
    print("unions.json", digest(raw))
    source = json.loads(raw, parse_float=F)
    expected = {(r["day"], r["family"], F(r["D"])): [tuple(map(F, x)) for x in r["union"]]
                for r in source}
    assert len(source) == len(expected) and tables.keys() == expected.keys()
    for key, rows in tables.items():
        merged = verify_group(key, rows, records, fixed, cuts)
        assert merged == expected[key], (key, merged)
        print(*key, "union", " ".join(f"[{lo},{hi}]" for lo, hi in merged))
    assert stats["exact_tail"] and stats["tied_atoms"] and stats["zero_weights"]
    assert stats["archive_sign_changes"] == 0
    print("PASS 12 groups, no sign change from mismatched prices in archive")
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
