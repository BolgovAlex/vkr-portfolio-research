"""Однократная классификация всех кандидатов lock, в том числе отказов"""

import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r139 import feed
from r139.feed import ALL, BUY, ONE, SELL, V, Z, check, total
from r139.results.astra.api import certificate
from r139.results.astra.report import section


def purchase_limit(s, buys, sales):
    # При сокращении удержания нет ветви распределения покупок
    if not s["held"] or s["H"] > s["K"]:
        check(s["cost_cap"] is None, "Лишний предел покупок")
        return False, False
    known, k, w = s["known"], s["k"], s["w"]
    cuts = {i: min(w[i], ONE * s["A0"]) for i in known}
    # Число обязательных к продаже акций равно округленному вверх избытку
    forced = s["e"]
    for i in known:
        lot = s["prices"][i] / V
        forced += lot * max(0, -((cuts[i] - k[i]) // lot))
    left = 1 - s["m"] / ONE - SELL * forced
    cap = max(Z, left / BUY)
    check(forced == sales and cap == s["cost_cap"] and buys <= cap,
          "Расходы на известные продажи или предел покупок")
    need = total(max(Z, cuts[i] - k[i]) for i in known)
    other = min(need, s["K"] - s["H"], s["C"] / (1 + BUY))
    return left < 0, cap < other


def classify(s) -> dict:
    cert = certificate(s)
    known, d, p = s["known"], s["delta"], s["prices"]
    buys = total(max(d[i], 0) * p[i] / V for i in known)
    sales = s["e"] + total(max(-d[i], 0) * p[i] / V for i in known)
    nav = 1 - BUY * buys - SELL * sales
    negative, binds = purchase_limit(s, buys, sales)

    # Проверка решения через подписанные количества при x = c
    final = tuple(s["k"][i] + d[i] * p[i] / V if i in known else x
                  for i, x in enumerate(s["c"]))
    covered_ok = all(0 <= final[i] <= s["w"][i] for i in known)
    frozen_ok = all(final[i] <= s["w"][i] for i in s["held"])
    limits_ok = (s["C"] >= (1 + BUY) * buys and total(final) <= ALL * nav
                 and max(final, default=Z) <= ONE * nav and covered_ok)
    decision = feed.decide(s, "lock")
    admitted = decision is not None
    check(admitted == (limits_ok and frozen_ok), "Гарантия на верхней границе")
    check(nav <= cert["upper_nav"] and not (admitted and cert["impossible"]),
          "Противоречие с сертификатом")
    reason = cert["reason"]
    action = any(d)
    return dict(
        n=1, active=admitted and action, empty=admitted and not action,
        rejected=not admitted, impossible=cert["impossible"],
        target=reason == "FROZEN_TARGET", aggregate=reason == "FROZEN_TOTAL",
        single=reason == "FROZEN_SINGLE",
        unknown=not admitted and not cert["impossible"],
        only_frozen=limits_ok and not frozen_ok,
        only_frozen_active=limits_ok and not frozen_ok and action,
        cap_negative=negative, cap_binds=binds,
        cap_binds_admitted_buy=binds and admitted and buys > 0,
    )


def analyze(data) -> dict:
    groups = {}
    seen = set()
    ready = Counter()
    for signal in feed.walk(data):
        s: dict = signal
        check(s["day"] not in seen, "Повтор сигнала")
        seen.add(s["day"])
        window = "strict" if s["end"] <= feed.STRICT_END else "late"
        ready[window] += int(s["ready"])
        row = classify(s)
        bucket = groups.setdefault((window, s["group"]), Counter())
        bucket.update({key: int(value) for key, value in row.items()})

    rows = []
    for (window, group), r in sorted(groups.items(), key=lambda item: (
            item[0][0] != "strict", item[0][1])):
        check(r["active"] + r["empty"] + r["rejected"] == r["n"]
              and r["impossible"] + r["unknown"] == r["rejected"]
              and r["target"] + r["aggregate"] + r["single"] == r["impossible"],
              "Разбиение исходов допуска")
        rows.append(dict(window=window, group=group, **r))
    counts = {r["group"]: r["n"] for r in rows if r["window"] == "strict"}
    check(len(seen) == 137 and counts == dict(complete=7, new=22, old=78),
          "Область применения")
    return dict(scope=dict(signals=len(seen), ready=ready.total(),
                           strict_signals=sum(counts.values()), strict_ready=ready["strict"]),
                status="PASS", mode="lock", rows=rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    check(repo.resolve() == Path(__file__).resolve().parents[5], "Корень проекта")
    out.mkdir(parents=True, exist_ok=False)
    summary = analyze(data)
    rows = summary["rows"]
    with (out / "certificates.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
