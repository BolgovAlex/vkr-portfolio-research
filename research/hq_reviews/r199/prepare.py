"""Предыдущий контроль покупок после подтверждения продаж, без открытия будущего"""

import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r185 import feed as previous
from r199 import feed as f


def build():
    cases = {}
    for m in f.MODELS:
        for mode in f.MODES:
            sold = previous.sold(m, mode)
            s = f.extract(sold)
            cases[f"{m}/{mode}"] = s
            baseline = sold["sales"]["guard"]
            point = f.evaluate(s, 0, f.initial(s))
            f.require(
                point["reserve"] == baseline["reserve"]
                and point["nav"] == baseline["nav_floor"],
                "резерв",
            )
            f.require(
                point["ok"] == (baseline["status"] != "BREACH"), "исходный контроль"
            )
    return (
        json.dumps(cases, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    output = build()
    if args.write:
        with f.FILE.open("xb") as file:
            file.write(output)
    f.require(f.FILE.read_bytes() == output, "общий вход")
    print("calendar TEST nine packets after sales at step 72")
