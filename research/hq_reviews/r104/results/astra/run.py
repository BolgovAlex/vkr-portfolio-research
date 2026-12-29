"""Публичный повтор R104 Astra без чтения исходов и переноса состояния"""

from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kelly import target
from manuscript import section
from study import CASH, CLAIM, FIXED, OLD, USD, budget, usd
from tables import build

BASE = "abe9b4b8effe32f02f5b290f4a19a17b3858c54e"
MANIFEST = "630a18646c4b09de40ddd306143b0d1b0d6e9688beef3a72b4b03006774a34d2"


def signals(root):
    folder = root / "research/hq_reviews/r104"
    file = folder / "astra.sha256"
    if sha256(file.read_bytes()).hexdigest() != MANIFEST:
        raise ValueError("STOP manifest")
    for line in file.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ")
        if sha256((root / name).read_bytes()).hexdigest() != digest:
            raise ValueError("STOP input hash " + name)
    with (folder / "shared/signal.csv").open(encoding="utf-8", newline="") as src:
        items = list(csv.DictReader(src))
    if [r["month"] for r in items] != [f"{1997+i//12}-{1+i%12:02d}" for i in range(300)]:
        raise ValueError("STOP signal axis")
    return items


def funding_example():
    # Граница покрытия на пустом учебном счете при тех же отметках и размере требования
    cash = 20 * USD
    old = (0, 0)
    q = target(cash + CLAIM, old, "UD", FIXED)
    one = budget((1, 0), old, FIXED)
    return dict(cash_usd=usd(cash), claim_usd=usd(CLAIM), nav_usd=usd(cash + CLAIM),
                codes="UD", mark_a=FIXED[0], mark_b=FIXED[1], target_a=q[0], target_b=q[1],
                need_usd=usd(budget(q, old, FIXED)), affordable_a=min(q[0], cash // one))


def summary(items, data) -> dict:
    changes = {model: {r["comparison"]: r for r in data["effects"]
                       if r["codes"] == "ALL" and r["model"] == model} for model in ("H", "B")}
    changed = Counter(r["month"] for r in data["thresholds"] if r["l1"])
    moving = [r for r in data["transitions"] if r["comparison"] == "claim"]
    active_legs = [(r, i) for r in moving for i in ("a", "b") if r["dq_" + i]]
    points = [r for r in data["curve"] if r["new_h"] or r["new_b"]]
    extremes = {}
    for model in ("H", "B"):
        rows = [r for r in data["thresholds"] if r["model"] == model]
        first = next(r for r in rows if r["is_first"])
        extremes[model] = dict(first_month=first["month"], first_new_lot_usd=first["first_usd"],
                               max_l1=max(r["l1"] for r in rows), max_l1_months=[
                                   r["month"] for r in rows if r["max_l1"]],
                               max_delta_usd=next(r["delta_usd"] for r in rows if r["max_delta_usd"]))
    return dict(status="SYNTHETIC_ONLY", role="astra", base_sha=BASE,
                manifest_sha256=MANIFEST, python="CPython 3.13", months=len(items),
                first=items[0]["month"], last=items[-1]["month"], old=OLD,
                cash_usd=usd(CASH), claim_usd=usd(CLAIM), snapshots=len(data["targets"]),
                models=changes, rounding=data["rounding"], thresholds=extremes,
                claim_effect=dict(decisions=len(moving), changed=sum(changed.values()),
                                  changed_both_models=sum(k == 2 for k in changed.values()),
                                  changed_one_model=sum(k == 1 for k in changed.values()),
                                  changed_neither_model=len(items) - len(changed),
                                  positions_up=len(active_legs),
                                  cap_weight_unchanged=sum(not r["weight_changed_" + i]
                                                           for r, i in active_legs),
                                  first_break=points[0], last_first_break=points[-1],
                                  endpoint=data["curve"][-1]),
                small_cash_control=funding_example(),
                learning="STOP", trading="STOP", joint_run="STOP",
                execution="UNKNOWN", broad_market="UNKNOWN", new_market_account_years=0)


def main(root, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        items = signals(root)
        data = build(items)
        info = summary(items, data)
        prose = section(data, info)
    except (ValueError, KeyError, FileNotFoundError) as error:
        reason = str(error) if isinstance(error, ValueError) else type(error).__name__
        info = dict(status="UNKNOWN" if reason.startswith("UNKNOWN") else "STOP",
                    reason=reason, base_sha=BASE, manifest_sha256=MANIFEST,
                    python="CPython 3.13", trading="STOP", execution="UNKNOWN")
    else:
        for name, rows in data.items():
            with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
        (out / "section.md").write_text(prose, encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(info, ensure_ascii=False, indent=2)
                                       + "\n", encoding="utf-8")
    print(info["status"])
    return int(info["status"] != "SYNTHETIC_ONLY")


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
