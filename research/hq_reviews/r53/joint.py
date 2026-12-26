"""Совместная приемка R52. Цена одной записи, стоимость и вывод о решении."""
import csv
from math import comb
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r52"
MODES = ("OPEN", "BAND20")
CLAIMS = ("BM", "MH", "G_H", "G_B", "G_M")


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def by(owner, table, keys):
    directory = (BASE if owner == "base" else HERE) / "inputs"
    if owner not in ("base", "hq"):
        directory = BASE / "results" / owner / "output"
    data = {}
    with (directory / (table + ".csv")).open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            key = tuple(r[k] for k in keys.split())
            require(r["scope"] == "PREFIX_R25_R33" and key not in data, table, key)
            data[key] = r
    return data


def values(keys):
    forms = by("base", "forms", "model variant")
    norms = by("sol_1", "valuation", "model mode basis")
    packages = by("sol_1", "packages", "model mode")
    amounts = by("sol_2", "bounds", "model variant mode fixed_group")
    budgets = by("sol_2", "joint_budget", "mode threshold_micro")
    impact = by("sol_3", "rights_impact", "model variant event_key")
    needed = set()
    for (m, v), form in forms.items():
        for k, item in keys.items():
            coef = int(form[k])
            if v == "FULL" and coef:
                needed.add(k)
            if k.startswith("D:"):
                row = impact[m, v, k]
                change = -coef * int(item["value"])
                require(change == int(row["excluded_w_delta_micro"])
                        == int(row["excluded_cash_delta_micro"]) +
                        int(row["excluded_open_rights_delta_micro"]), m, v, k)
        for mode in MODES:
            exact = amounts[m, v, mode, "ALL"]
            require(exact["min_micro"] == exact["max_micro"] == form["known_micro"], m, v)
            if v == "FULL":
                row = norms[m, "OPEN", "ALL_PRICES_RIGHTS_UNKNOWN"]
                known = amounts[m, v, mode, "PRICES"]
                require(row["low_micro"] == known["min_micro"] and
                        row["high_micro"] == known["max_micro"], mode, m)
    prices = {k for k in needed if k.startswith("P:")}
    require(len(needed) == 13 and len(prices) == 11, "exact")
    require(set(packages["ALL", "OPEN"]["fixed_keys"].split()) == prices, "norms")
    for mode in MODES:
        exact = budgets[mode, "0"]
        require(set(exact["fixed_keys"].split()) == needed and
                int(exact["min_records"]) == len(needed), mode)
    return needed


def signs(keys, needed):
    losses = by("astra", "losses", "mode key")
    missing = by("hq", "missing_one", "mode unit claim group")
    limits = by("hq", "missing_counts", "mode unit claim missing")
    front = by("sol_3", "frontier", "mode assertion rights_budget")
    rights = by("sol_3", "by_rights", "rights_mask")
    prices = by("sol_4", "minimum_sets", "mode claim")
    unit = by("astra", "unit", "mode goal")
    joint = by("astra", "frontier", "mode goal d")
    for mode in MODES:
        critical = set()
        for claim in CLAIMS:
            forced = set()
            for k in keys:
                single = missing[mode, "key", claim, k]
                require(single["loss_micro"] == losses[mode, k][claim.lower() + "_micro"],
                        mode, claim, k)
                if single["guaranteed_positive"] == "0":
                    forced.add(k)
            critical |= forced
            first = limits[mode, "key", claim, "1"]
            require(len(forced) == int(first["can_be_negative"]), mode, claim)
            ref = prices[mode, claim]
            fixed = front[mode, claim, "7"]
            require(ref["minimum_prices"] == fixed["min_prices"] and
                    ref["price_keys"] == fixed["fixed_prices"] and
                    ref["margin_micro"] == fixed["worst_margin_micro"], mode, claim)
            field = mode + "_" + claim + "_min_prices"
            require({r[field] for r in rights.values()} == {ref["minimum_prices"]}
                    and len(rights) == 128, mode, field)
        five = unit[mode, "FIVE"]
        require(critical == set(five["intersection"].split()), mode, "forced")
        extra = critical - needed
        require({keys[k]["symbol"] for k in extra} ==
                {"AEP", "COST", "D", "DG", "ED", "EVRG", "LMT"}, mode, "sales")
        require(all(k.startswith("P:") for k in extra), mode, "type")
        for claim in CLAIMS:
            require(all(losses[mode, k][claim.lower() + "_micro"] == "0"
                        for k in keys.keys() - needed - extra), mode, claim, "sufficiency")
        for goal in ("FIVE", "LEAD"):
            best = unit[mode, goal]
            for d in range(8):
                r = joint[mode, goal, str(d)]
                require(r["min_prices"] == best["min_records"] and
                        int(r["count"]) == comb(7, d) * int(best["count"]), mode, goal, d)
        print(mode, "exact NAV", len(needed), "extra prices for five claims", len(extra))


if __name__ == "__main__":
    data = {k: v for (k,), v in by("base", "keys", "key").items()}
    require(len(data) == 29, "keys")
    signs(data, values(data))
    print("MATCH 9 values, 63 rights, 290 individual losses, 128 masks, 32 frontiers")
