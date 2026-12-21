"""R23. Подготовить входы IOC вне репозитория, без расчета исполнений."""
import argparse
import csv
import hashlib
import io
import itertools
import json
from pathlib import Path
import urllib.request
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
REGISTRY = "736e4b89dddeec96afb495249ab4679e5fc066aa35f31e0a871d6856f792dfe2"
NS = 10**9
SIGNALS = range(36000, 55801, 1800)
DELAYS = (0, 100, 1000)
SYMBOLS = ("AMZN", "INTC", "MSFT")
LIMITS = (0, 10, 100)
SIZES = (100, 500, 2000, 10000)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def registry():
    content = (HERE / "sources.csv").read_bytes()
    require(digest(content) == REGISTRY, "sources.csv SHA-256")
    return {r["symbol"]: r for r in csv.DictReader(content.decode().splitlines())}


def archive(source, cache, download):
    path = cache / (source["symbol"] + ".zip")
    size = int(source["bytes"])
    if path.exists():
        require(path.stat().st_size == size, path.name + " bytes")
        data = path.read_bytes()
    else:
        require(download, path.name + " missing")
        with urllib.request.urlopen(source["url"], timeout=60) as response:
            data = response.read(size + 1)
    require(len(data) == size and digest(data) == source["sha256"], path.name + " SHA-256")
    if not path.exists():
        cache.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(data)
    return data


def picoseconds(s):
    seconds, _, part = s.partition(b".")
    require(seconds.isdigit() and (not part or part.isdigit()) and len(part) <= 12, "timestamp")
    return int(seconds) * NS * 1000 + int(part.ljust(12, b"0"))


def levels(values, side):
    # side = 1 для предложений, -1 для спроса
    result = []
    for pos in range(0 if side == 1 else 2, 40, 4):
        price, amount = values[pos:pos+2]
        if (price, amount) == (side * 9999999999, 0):
            continue
        require(0 < price < 9999999999 and amount > 0 and len(result) == pos // 4, "price/size")
        require(not result or side * (price - result[-1][0]) > 0, "levels out of order")
        result.append([price, amount])
    return result


def snapshot(bound, prev):
    state = dict(bound_ns=bound, row=None, time_ps=None, age_ps=None,
                 asks=[], bids=[], status="UNKNOWN", reason="NO_PREVIOUS")
    if prev is None:
        return state
    n, t, halted, raw = prev
    values = list(map(int, raw.split(b",")))
    require(len(values) == 40 and t < bound * 1000, "snapshot alignment")
    asks, bids = levels(values, 1), levels(values, -1)
    state.update(row=n, time_ps=t, age_ps=bound*1000-t)
    if halted:
        state["reason"] = "HALTED"
    elif bound*1000-t > 60*NS*1000:
        state["reason"] = "STALE"
    elif not asks or not bids:
        state["reason"] = "EMPTY_SIDE"
    elif bids[0][0] >= asks[0][0]:
        state["reason"] = "LOCKED_OR_CROSSED"
    else:
        state.update(status="OK", reason="", asks=asks, bids=bids)
    return state


def select(messages, books, bounds):
    """Проверить синхронность всех строк. Цены извлекать только на заданных срезах"""
    pending = iter(bounds)
    bound = next(pending, None)
    history, prev, halted, n = {}, None, False, 0
    for n, (msg, book) in enumerate(itertools.zip_longest(messages, books), 1):
        require(msg is not None and book is not None, f"pair {n}")
        fields = msg.rstrip().split(b",")
        require(len(fields) == 6 and book.count(b",") == 39, f"columns {n}")
        t = picoseconds(fields[0])
        require(prev is None or t >= prev[1], f"time {n}")
        while bound is not None and t >= bound * 1000:
            history[bound] = snapshot(bound, prev)
            bound = next(pending, None)
        if fields[1] == b"7":
            require(fields[4] in (b"-1", b"0", b"1"), f"halt {n}")
            halted = fields[4] != b"1"
        prev = n, t, halted, book
    require(n and bound is None, "sample stops before last observation")
    return n, history


def limit_price(state, side, offset):
    if state["status"] != "OK":
        return ""
    if side == "BUY":
        return state["asks"][0][0] * (10000 + offset) // 1000000 * 100
    require(side == "SELL", "side")
    return (state["bids"][0][0] * (10000 - offset) + 999999) // 1000000 * 100


def queue(symbol, history):
    for sec, side, size, offset in itertools.product(SIGNALS, ("BUY","SELL"), SIZES, LIMITS):
        order_id = f"{symbol}-{sec}-{side}-{size}-{offset}"
        limit = limit_price(history[sec*NS], side, offset)
        for ms in DELAYS:
            yield dict(case_id=f"{order_id}-{ms}", order_id=order_id, symbol=symbol,
                       signal_ns=sec*NS, arrival_ns=sec*NS+ms*10**6, delay_ms=ms,
                       side=side, shares=size, offset_bp=offset, limit_1e4=limit)


def table(rows):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


def packet(symbol, data):
    bounds = [s*NS+ms*10**6 for s in SIGNALS for ms in DELAYS]
    stem = symbol + "_2012-06-21_34200000_57600000_"
    with ZipFile(io.BytesIO(data)) as z, z.open(stem+"message_10.csv") as msg, \
            z.open(stem+"orderbook_10.csv") as books:
        n, history = select(msg, books, bounds)
    rows = list(queue(symbol, history))
    require(len(history) == 36 and len({r["case_id"] for r in rows}) == 864, "grid")
    texts = [json.dumps(dict(symbol=symbol, **s), separators=(",", ":"), sort_keys=True)
             for s in history.values()]
    files = {"snapshots.jsonl": ("\n".join(texts)+"\n").encode(), "orders.csv": table(rows)}
    receipt = dict(symbol=symbol, events=n, snapshots=len(history),
                   ok=sum(s["status"] == "OK" for s in history.values()), cases=len(rows),
                   snapshots_sha256=digest(files["snapshots.jsonl"]), orders_sha256=digest(files["orders.csv"]))
    return files, receipt


def outside(path):
    root = HERE.parents[2]
    require(root not in (path.resolve(), *path.resolve().parents), "use a directory outside Git")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--symbol", choices=SYMBOLS)
    args = parser.parse_args()
    cache, dest = outside(args.cache), outside(args.dest)
    require(not dest.exists() and dest != cache, "new dest required")
    inputs = registry()
    with (HERE/"kit.csv").open(newline="") as f:
        expected = {r["symbol"]: r for r in csv.DictReader(f)}
    for symbol in ((args.symbol,) if args.symbol else SYMBOLS):
        files, receipt = packet(symbol, archive(inputs[symbol], cache, args.download))
        require({k:str(v) for k,v in receipt.items()} == expected[symbol], symbol + " receipt")
        folder = dest / symbol
        folder.mkdir(parents=True)
        for name, content in files.items():
            (folder/name).write_bytes(content)
        print("PASS", symbol, receipt["events"], receipt["ok"], receipt["cases"])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(f"STOP {error}")
