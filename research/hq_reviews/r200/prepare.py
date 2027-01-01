"""По одному защищенному учебному пути на метод, решение до появления исхода"""

import sys, json, argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r200 import feed as f


def prepare():
    trades = {}
    buys = {}
    closes = {}
    for m in f.MODELS:
        state = f.previous.sold(m, "full")
        plan = f.protection(state)
        doc = f.guard.simulated(plan, "full")
        check = f.guard.verified_reply(f.guard.feed.extract(state), plan, doc)
        buys[m] = check["reply"]
        trades[m] = f.engine.advance(state, buys[m])
        f.require(f.engine.stage(trades[m]) == "close", "покупки")
    for m in f.MODELS:
        close = f.engine.template(trades[m])
        close["data"] = f.previous.closed(m, "full")["close"]["reply"]["data"]
        done = f.engine.advance(trades[m], close)
        f.require(f.engine.stage(done) == "done", "закрытие")
        closes[m] = close
    return {"buys": buys, "close": closes}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    for name, value in prepare().items():
        out = f.HERE / "shared" / (name + ".json")
        payload = (
            json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ).encode()
        if args.write:
            with out.open("xb") as file:
                file.write(payload)
        else:
            f.require(out.read_bytes() == payload, "повтор общего входа")
    print("MATCH R200 TEST", len(f.MODELS), "paired paths")
