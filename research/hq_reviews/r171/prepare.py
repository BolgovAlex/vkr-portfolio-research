"""Однократный поиск порядка покупок штабом без последующих исходов"""

from hashlib import sha256
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r171 import feed


class Exhausted(Exception):
    pass


def search(stage, limit=feed.LIMIT):
    order = stage.order
    full = (1 << len(order)) - 1
    simple = {(1 << k) - 1: stage.safe((1 << k) - 1) for k in range(len(order) + 1)}
    bad = next((m.bit_count() for m, ok in simple.items() if not ok), None)
    extra = {}
    blocked = set()

    def result(status, chosen=None):
        return dict(status=status, order=chosen, first_bad=bad, extra=len(extra))

    if not simple[0] or not simple[full]:
        return result("STOP")
    if bad is None:
        return result("BASE", list(order))

    def visit(mask):
        if mask == full:
            return []
        if mask in blocked:
            return None
        for j, i in enumerate(order):
            nxt = mask | (1 << j)
            if nxt == mask:
                continue
            if nxt not in simple and nxt not in extra:
                if len(extra) >= limit:
                    raise Exhausted
                extra[nxt] = stage.safe(nxt)
            if simple.get(nxt, extra.get(nxt)):
                tail = visit(nxt)
                if tail is not None:
                    return [i] + tail
        blocked.add(mask)
        return None

    try:
        found = visit(0)
    except Exhausted:
        return result("UNKNOWN")
    return result("STOP") if found is None else result("ROUTE", found)


def solve(b, paths):
    a = feed.Stage(b, paths, 0)
    legs = [search(a), search(feed.Stage(b, paths, 1))]
    omit = not a.safe(a.full - 1) if a.order else None
    return dict(status=feed.resolve([p["status"] for p in legs]), legs=legs, omit=omit)


def main(root, file):
    feed.require(not file.exists(), "Нужен новый выход")
    rows = feed.previous.panel(root)
    plans = [{key: solve(b, r["paths"]) for key, b in r["books"].items()} for r in rows]
    feed.require(sum(map(len, plans)) == 615, "Число состояний")
    raw = (json.dumps(plans, sort_keys=True, separators=(",", ":")) + "\n").encode()
    with file.open("xb") as f:
        f.write(raw)
    print(sha256(raw).hexdigest() + "  routes.json")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]))
    except Exception:
        raise SystemExit("STOP - подготовка порядка покупок") from None
