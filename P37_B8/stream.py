"""Sol 1 interface. Only exact, frozen, externally authenticated input.

Input JSONL: [q, own_M] per line, strict worst to best key order.
The detached manifest binds every integer coefficient and the upstream receipt.
A locally supplied digest without an independent trust root proves nothing.
"""
from fractions import Fraction as Q
from hashlib import sha256
import json
from math import lcm
from pathlib import Path
import tempfile

from screen import Endpoint, Filter, local, Y

CUT = Q(17, 25)


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def encode(x):
    return json.dumps(x, separators=(",", ":"), sort_keys=True, ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(x):
    return sha256(encode(x)).hexdigest()


def scale(h, j, e=Q(1, 10**9)):
    """No decimal rendering of binary64. For decimal inputs pass Fraction."""
    def exact(x):
        if type(x) not in (int, float, Q):
            raise TypeError("inexact coefficient")
        return Q(x)
    h, j, e = tuple(map(exact, h)), tuple(map(exact, j)), exact(e)
    need(e > 0 and len(h) == len(j), "scale")
    unit = lcm(*(x.denominator for x in h+j+(e,)))
    return dict(unit=unit, e=int(e*unit), H=[int(x*unit) for x in h],
                J=[int(y*unit) for y in j])


def validate(c, trusted):
    need(trusted and digest(c) == trusted, "missing or wrong external digest")
    need(c["format"] == "P37-B8-v1" and c["complete"] is True, "unknown coverage")
    need(c["order"] == "worst-first" and c["stage"] == "variance_pass", "stage/order")
    need(c["threshold"] in ("decimal", "binary64"), "threshold")
    for k in ("source_sha256", "rows_sha256"):
        need(len(c[k]) == 64 and len(bytes.fromhex(c[k])) == 32, k)
    for k in ("count", "bytes", "unit", "e", "reserve_unit"):
        need(type(c[k]) is int and c[k] >= (0 if k in ("count", "bytes") else 1), k)
    eps = Q(1, 10**9) if c["threshold"] == "decimal" else Q(1e-9)
    need(Q(c["e"], c["unit"]) == eps, "wrong e")
    ids = c["ids"]
    need(type(ids) is list and all(type(v) is str and v for v in ids)
         and all(x < y for x, y in zip(ids, ids[1:])), "IDs")
    for k in ("S", "H", "J", "marks", "reserves", "caps"):
        vec = c[k]
        need(len(vec) == len(ids) and all(type(t) is int for t in vec), k)
    need(all(t > 0 for t in c["marks"]+c["reserves"]), "money")
    need(all(0 <= s <= cap for s, cap in zip(c["S"], c["caps"])), "S")
    for k in ("J_rank", "F_rank"):
        r = c[k]
        need(r is None or type(r) is int and 0 <= r < c["count"], k)


def unpack(c, raw):
    q, m = json.loads(raw)
    need(type(q) is list and type(m) is list and len(q) == len(m) == len(c["H"])
         and q != m, "invalid vectors")
    t = r = dt = dr = 0
    h, j = [], []
    for x, y, cap, price, reserve, b, d in zip(
            q, m, c["caps"], c["marks"], c["reserves"], c["H"], c["J"]):
        if type(x) is not int or type(y) is not int or not (0 <= x <= cap and 0 <= y <= cap):
            raise ValueError("invalid lot")
        diff = x-y
        t += x*price
        r += x*reserve
        dt += diff*price
        dr += diff*reserve
        h.append(diff*b)
        j.append(diff*d)
    need(t > 0 and dt == dr == 0, "wrong bucket")
    a, b = sum(h), sum(j)
    lines = ((a, b),) + tuple((a-u, b-v) for u, v in zip(h, j))
    return (-t, r, q), lines


def full(c, stream):
    stream.seek(0)
    cumulative = sha256()
    prev, n, size = None, 0, 0
    for raw in stream:
        cumulative.update(raw)
        size += len(raw)
        need(raw.endswith(b"\n"), "broken line")
        key, lines = unpack(c, raw)
        need(prev is None or prev > key, "unordered or duplicate")
        prev = key
        n += 1
        yield c["count"]-n, lines, raw
    need(n == c["count"] and size == c["bytes"] and
         cumulative.hexdigest() == c["rows_sha256"], "full stream mismatch")


def reduced(c, stream, receipt, a):
    """Use only the original ranks. Hash checks execute on iterator exhaustion."""
    stream.seek(0)
    cumulative = sha256()
    prev, n, size = c["count"], 0, 0
    for record in stream:
        cumulative.update(record)
        size += len(record)
        number, raw = record.split(b"\t", 1)
        rank = int(number)
        need(0 <= rank < prev, "reduced order")
        n += 1
        prev = rank
        _, lines = unpack(c, raw)
        yield rank, local(lines, a)
    need((n, size, cumulative.hexdigest()) == receipt, "reduced stream mismatch")


def seal(c, source, trusted, scratch):
    """Return a receipt after two complete source scans. scratch is private."""
    validate(c, trusted)
    end = Endpoint(c["e"])
    f = None
    for rank, lines, _ in full(c, source):
        end.accept(rank, lines)
        if rank == c["F_rank"]:
            f = lines
    a, barrier = Q(0), None
    if end.w is not None and end.w == c["J_rank"] and f is not None:
        def at_cut(row):
            return min(local(row, CUT), key=lambda x: x[0])[0]
        barrier = Q(at_cut(f)-at_cut(end.anchor)-c["e"]*CUT.denominator,
                    c["unit"]*CUT.denominator)
        if barrier > 0:
            a = CUT
    filt = Filter(end, a)
    need(scratch.seek(0, 2) == 0, "scratch not empty")
    reduced_hash, size = sha256(), 0
    for rank, lines, raw in full(c, source):
        if filt.visit(rank, local(lines, a)):
            record = str(rank).encode()+b"\t"+raw
            need(scratch.write(record) == len(record), "short write")
            reduced_hash.update(record)
            size += len(record)
    scratch.flush()
    stamp = (filt.kept, size, reduced_hash.hexdigest())
    # If bounds settle the answer, still check the reduced file byte for byte.
    kept = reduced(c, scratch, stamp, a)
    answer = filt.finish(kept)
    for _ in kept:
        pass
    answer.update(a=a, guard_usd=barrier, source_count=c["count"], source_bytes=c["bytes"],
                  endpoint_max_usd=None if end.top is None else Q(end.top, c["unit"]),
                  contract_sha256=trusted, rows_sha256=c["rows_sha256"],
                  kept_bytes=size, kept_sha256=stamp[2], status="VERIFIED")
    return {k: ([str(x[0]), x[1]] if isinstance(x, tuple) else
                str(x) if isinstance(x, Q) else x) for k, x in answer.items()}


def check(c, source, trusted, scratch):
    """Seekable binary streams. Use a new private scratch, never the source."""
    try:
        need(source is not scratch, "same stream")
        return seal(c, source, trusted, scratch)
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, OSError,
            MemoryError, RecursionError, AttributeError) as exc:
        return {"status": "UNKNOWN", "reason": str(exc) or type(exc).__name__}


def run(manifest, rows, trusted, keep=None):
    """If supplied, keep must be a NEW path. Ignore any output on UNKNOWN."""
    try:
        raw = Path(manifest).read_bytes()
        need(trusted and sha256(raw).hexdigest() == trusted, "untrusted manifest bytes")
        c = json.loads(raw)
        with Path(rows).open("rb") as source:
            with (tempfile.TemporaryFile() if keep is None
                  else Path(keep).open("x+b")) as scratch:
                return check(c, source, trusted, scratch)
    except (ValueError, OSError, TypeError, MemoryError, RecursionError) as exc:
        return {"status": "UNKNOWN", "reason": str(exc) or type(exc).__name__}


def verify_receipt(manifest, rows, trusted, keep, receipt):
    """Check completeness by replay plus a hash of the supplied reduction.

    An equal caller-supplied digest of the reduced file alone is insufficient.
    """
    try:
        result = run(manifest, rows, trusted)
        if result.get("status") != "VERIFIED" or encode(result) != encode(receipt):
            return False
        h = sha256()
        size = count = 0
        with Path(keep).open("rb") as file:
            for chunk in iter(lambda: file.read(1 << 20), b""):
                h.update(chunk)
                size += len(chunk)
                count += chunk.count(b"\n")
        return (count == result["retained"] and size == result["kept_bytes"]
                and h.hexdigest() == result["kept_sha256"])
    except (OSError, ValueError, TypeError, MemoryError):
        return False


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("rows")
    parser.add_argument("trusted_sha256")
    parser.add_argument("--keep")
    args = parser.parse_args()
    result = run(args.manifest, args.rows, args.trusted_sha256, args.keep)
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if result["status"] == "VERIFIED" else 2)
