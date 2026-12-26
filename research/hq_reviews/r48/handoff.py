"""Общие входы R48. Цены для оценки второго пакета хранятся отдельно от его лимитов"""
from hashlib import sha256
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from funding import A, B, F, HQ, MODELS, ROOT, check, keyed, read, write

FILES = (
    "r20/prefix/archive_orders.csv",
    "r21/results/terra_a/fills.csv",
    "r21/results/sol_2/output/expected_daily.csv",
    "r21/all_events.csv",
    f"r21/market/{A}/closes.csv",
    f"r21/market/{B}/closes.csv",
    "r47/results/astra/output/events.csv",
    "r47/results/sol_3/output/receipts.csv",
)


def cents(value):
    n = F(value)*100
    check(n.denominator == 1 and n > 0, "cents", value)
    return int(n)


def handoff(dest):
    paths = [HQ / name for name in FILES]
    hashed = {r["path"]: r["sha256"] for r in read(HQ/"r47/inputs/kit.csv")}
    quotes = HQ/"r21/market"
    for r in read(quotes/"manifest.csv"):
        hashed[(quotes/r["file"]).relative_to(ROOT).as_posix()] = r["sha256"]
    kit = []
    for path in sorted(paths):
        name = path.relative_to(ROOT).as_posix()
        digest = sha256(path.read_bytes()).hexdigest()
        if path not in paths[6:]:
            check(digest == hashed[name], name)
        kit.append(dict(path=name, sha256=digest))

    keys = "model", "signal", "execution", "security_id"
    orders, fills = (keyed(read(p), *keys) for p in paths[:2])
    check(orders.keys() == fills.keys() and len(orders) == 67, "orders")
    closes = keyed(read(paths[4])+read(paths[5]), "date", "security_id")
    prices, sizes = {}, {}
    buys, valuation = [], []
    for k in sorted(orders):
        m, sig, day, sid = k
        q = int(orders[k]["signed_order"])
        p = cents(fills[k]["fill_price_usd"])
        u = cents(orders[k]["order_limit_usd"])
        check(q == int(fills[k]["archived_fill"]) and q and m in MODELS, k)
        check((sig, day) in ((A, "2020-01-02"), (B, "2020-02-03")), k)
        check(p == cents(closes[day, sid]["close_usd"]) and q*(u-p) >= 0, k)
        if sig == A:
            check(q > 0 and prices.setdefault(sid, (p, u)) == (p, u), k)
            sizes[m, sid] = q
        elif q > 0:
            buys.append(dict(model=m, security_id=sid, quantity=q, limit_cents=u))
            valuation.append(dict(model=m, security_id=sid, close_cents=p))
    check((len(prices), len(sizes), len(buys)) == (14, 30, 20), "dimensions")
    shocks = []
    for bit, sid in enumerate(sorted(prices)):
        p, u = prices[sid]
        qty = {m+"_qty": sizes.get((m, sid), 0) for m in MODELS}
        shocks.append(dict(bit=bit, security_id=sid, archive_cents=p, limit_cents=u, **qty))
    dest.mkdir()
    for name, rows in (("kit", kit), ("shocks", shocks), ("buys", buys), ("valuation", valuation)):
        write(dest / (name+".csv"), rows)
    print("MATCH 8 sources, 14 shared prices, 20 buy orders and 20 separate marks")


if __name__ == "__main__":
    handoff(Path(sys.argv[1]))
