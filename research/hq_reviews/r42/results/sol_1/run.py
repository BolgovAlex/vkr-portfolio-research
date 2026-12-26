"""Проверка норм 80% и 10% на закрепленной сетке глубины"""

import argparse
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
BASE = "263f830b318ed8c0155169284b3bd0b0b9a09baf"
HQ = "research/hq_reviews"
R42 = f"{HQ}/r42/inputs"
COMMON = f"{R42}/common.csv"
KIT = f"{R42}/kit.csv"
HANDOFF = f"{R42}/handoff.sha256"
MARK = f"{HQ}/r40/inputs/limits.csv"
COMBINED = f"{HQ}/r40/inputs/combined.csv"
DEPENDENCIES = (f"{HQ}/r26/results/sol_2/month_ledger.py", f"{HQ}/r29/results/sol_1/sources.py")
MODELS = ("H", "B", "M")
SIGNAL = "2020-02-28"
KEY = ("security_id", "trade_side", "depth_shares")
GRID_FIELDS = (*KEY, "unit_loss_usd",
               *(f"{model}_{field}" for model in MODELS for field in ("shares", "loss_usd")))
RISK_FIELDS = ("model", *KEY, "nav_usd", "slack80_usd", "slack10_usd", "tightest", "passes")
EQUITY_CAP = Fraction(4, 5)
ISSUE_CAP = Fraction(1, 10)


@dataclass(frozen=True)
class Margins:
    nav: Fraction
    slack80: Fraction
    slack10: Fraction
    tightest: str

    def after_loss(self, loss: Fraction) -> "Margins":
        return Margins(self.nav - loss, self.slack80 - EQUITY_CAP * loss,
                       self.slack10 - ISSUE_CAP * loss, self.tightest)

    @property
    def passes(self):
        return self.nav > 0 and min(self.slack80, self.slack10) >= 0


@dataclass(frozen=True)
class Curve:
    quantities: dict[str, int]
    losses: dict[str, list[Fraction]]


def assess(mark: Margins, losses: list[Fraction]) -> tuple[list[Margins], int | None]:
    scores = [mark.after_loss(loss) for loss in losses]
    minimum = next((depth for depth, score in enumerate(scores) if score.passes), None)
    return scores, minimum


def verified(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    if manifest["revision"] != BASE or set(hashes) != {COMMON, KIT, HANDOFF, MARK, COMBINED, *DEPENDENCIES}:
        raise ValueError("STOP другая ревизия или состав описи Sol 1")
    raw = {}
    for name in hashes:
        path = root / name
        if not path.is_file():
            raise FileNotFoundError(f"UNKNOWN отсутствует закрепленный вход {name}")
        if path.resolve() != path:
            raise ValueError(f"STOP закрепленный вход заменен ссылкой {name}")
        data = path.read_bytes()
        if sha256(data).hexdigest() != hashes[name]:
            raise ValueError(f"STOP отличается SHA-256 {name}")
        raw[name] = data
    return manifest, raw


def indexed(records, field):
    from research.hq_reviews.r29.results.sol_1.sources import require

    result = {}
    for row in records:
        key = row[field]
        require(key not in result, (key,), "повтор ключа")
        result[key] = row
    return result


def verify_handoff(manifest, raw):
    from research.hq_reviews.r29.results.sol_1.sources import require, rows

    hashes = manifest["sha256"]
    kit = indexed(rows(raw[KIT], ("path", "sha256")), "path")
    for name in (MARK, COMBINED, *DEPENDENCIES):
        require(kit.get(name, {}).get("sha256") == hashes[name], (name,), "отличается опись R42")
    handoff = {}
    for line in raw[HANDOFF].decode().splitlines():
        digest, name = line.split("  ", 1)
        require(name not in handoff, (name,), "повтор в хешах передачи")
        handoff[name] = digest
    for name in (KIT, COMMON):
        require(handoff.get(name) == hashes[name], (name,), "отличается хеш передачи R42")


def read_curves(records):
    from research.hq_reviews.r29.results.sol_1.sources import require

    grouped = {}
    for row in records:
        group = row["security_id"], row["trade_side"]
        depth = int(row["depth_shares"])
        require(bool(group[0]) and group[1] in ("BUY", "SELL") and depth >= 0,
                (*group, depth), "неверный ключ глубины")
        rows = grouped.setdefault(group, {})
        require(depth not in rows, (*group, depth), "повтор глубины")
        rows[depth] = row

    result = {}
    for group, rows in sorted(grouped.items()):
        require(0 in rows, group, "нет нулевой глубины", "UNKNOWN")
        unit = Fraction(rows[0]["unit_loss_usd"])
        quantities = {model: int(rows[0][f"{model}_shares"]) for model in MODELS}
        maximum = max(quantities.values())
        require(unit >= 0 and min(quantities.values()) >= 0 and maximum > 0,
                group, "неверный объем или удельная потеря")
        require(set(rows) == set(range(maximum + 1)), group, "неполный диапазон глубин", "UNKNOWN")
        losses = {model: [] for model in MODELS}
        for depth in range(maximum + 1):
            row = rows[depth]
            require(Fraction(row["unit_loss_usd"]) == unit, (*group, depth), "меняется удельная потеря")
            for model, quantity in quantities.items():
                loss = Fraction(row[f"{model}_loss_usd"])
                require(int(row[f"{model}_shares"]) == quantity and
                        loss == max(0, quantity - depth) * unit, (*group, depth, model),
                        "потеря или объем расходится с закрепленным профилем")
                losses[model].append(loss)
        result[group] = Curve(quantities, losses)
    return result


def mark_books(records):
    from research.hq_reviews.r29.results.sol_1.sources import require

    baseline = indexed((row for row in records if row["price"] == "MARK"), "model")
    require(baseline.keys() == set(MODELS), (), "нет трех границ MARK", "UNKNOWN")
    books = {}
    for model, row in baseline.items():
        key = model, SIGNAL, "MARK"
        require(row["signal"] == SIGNAL and row["scope"] == "CONDITIONAL" and
                row["authorization"] == "NOT_GRANTED" and row["submission"] == "STOP",
                key, "другая дата или статус границы MARK")
        nav = Fraction(row["full_nav_usd"])
        equity = Fraction(row["full_equity_usd"])
        money = sum(Fraction(row[field]) for field in ("full_settled_usd", "full_unsettled_usd", "rights_usd"))
        margin = Margins(nav, Fraction(row["full80_usd"]), Fraction(row["full10_usd"]), row["full10_security_id"])
        require(nav > 0 and nav == equity + money and margin.slack80 == EQUITY_CAP * nav - equity
                and bool(margin.tightest), key, "расходятся NAV и границы MARK")
        books[model] = margin
    return books


def budget_rows(combined, books, curves):
    from research.hq_reviews.r26.results.sol_2.month_ledger import text
    from research.hq_reviews.r29.results.sol_1.sources import require

    source = indexed(combined, "model")
    require(source.keys() == books.keys(), (), "нет трех бюджетов потерь", "UNKNOWN")
    result = []
    for model in MODELS:
        row = source[model]
        turnover = Fraction(row["turnover_usd"])
        cap = Fraction(row["loss_cap_usd"])
        mark = books[model]
        floor = mark.after_loss(cap)
        limit80, limit10 = mark.slack80 / EQUITY_CAP, mark.slack10 / ISSUE_CAP
        guarantee = "YES" if floor.passes else "NO"
        require(turnover > 0 and cap == turnover / 1000 and row["actual_execution"] == "UNKNOWN" and
                mark.tightest == row["full10_security_id"] and limit10 == Fraction(row["loss_to_10_usd"]) and
                floor.slack80 == Fraction(row["floor80_usd"]) and floor.slack10 == Fraction(row["floor10_usd"]) and
                guarantee == row["guarantee_full_within_cap"], (model,), "расходится бюджет потерь R40")
        scenario_losses = [loss for curve in curves.values() for loss in curve.losses[model]]
        result.append(dict(
            model=model, turnover_usd=text(turnover), loss_cap_usd=text(cap), nav_at_cap_usd=text(floor.nav),
            slack80_at_cap_usd=text(floor.slack80), slack10_at_cap_usd=text(floor.slack10), tightest=mark.tightest,
            loss_to_80_usd=text(limit80), loss_to_10_usd=text(limit10), guarantee_full_within_cap=guarantee,
            max_scenario_loss_usd=text(max(scenario_losses)),
            grid_rows_above_cap=sum(loss > cap for loss in scenario_losses),
        ))
    return result


def evaluate(books, curves):
    from research.hq_reviews.r26.results.sol_2.month_ledger import text
    from research.hq_reviews.r29.results.sol_1.sources import require

    risks, thresholds = [], []
    for (sid, side), curve in curves.items():
        max_depth = max(curve.quantities.values())
        scores_by_model = {}
        for model in MODELS:
            scores, minimum = assess(books[model], curve.losses[model])
            require(scores[-1] == books[model], (model, sid, side), "полная глубина расходится с MARK")
            scores_by_model[model] = scores
            at_min = scores[minimum] if minimum is not None else None
            previous = minimum - 1 if minimum is not None and minimum > 0 else None
            before = scores[previous] if previous is not None else None
            thresholds.append(dict(
                model=model, security_id=sid, trade_side=side, status="PASS" if at_min is not None else "STOP",
                order_shares=curve.quantities[model], max_depth_shares=max_depth,
                minimum_depth_shares=minimum, tightest=books[model].tightest,
                slack80_at_min_usd=text(at_min.slack80 if at_min else None),
                slack10_at_min_usd=text(at_min.slack10 if at_min else None),
                previous_depth_shares=previous,
                slack80_at_previous_usd=text(before.slack80 if before else None),
                slack10_at_previous_usd=text(before.slack10 if before else None),
            ))
        for depth in range(max_depth + 1):
            for model in MODELS:
                score = scores_by_model[model][depth]
                risks.append(dict(
                    model=model, security_id=sid, trade_side=side, depth_shares=depth,
                    nav_usd=text(score.nav), slack80_usd=text(score.slack80), slack10_usd=text(score.slack10),
                    tightest=score.tightest, passes="YES" if score.passes else "NO",
                ))
    return risks, thresholds


def assemble(manifest, raw):
    from research.hq_reviews.r29.results.sol_1.sources import require, rows

    verify_handoff(manifest, raw)
    records = rows(raw[COMMON], GRID_FIELDS)
    curves = read_curves(records)
    require(len(records) == 1681 and len(curves) == len({sid for sid, _ in curves}) == 19,
            (), "размер закрепленной сетки отличается")
    count_by_model = tuple(sum(curve.quantities[model] > 0 for curve in curves.values()) for model in MODELS)
    shared = sum(sum(qty > 0 for qty in curve.quantities.values()) > 1 for curve in curves.values())
    require(count_by_model == (13, 14, 14) and shared == 13, (), "состав заявок H, B и M отличается")
    books = mark_books(rows(raw[MARK]))
    risks, thresholds = evaluate(books, curves)
    budgets = budget_rows(rows(raw[COMBINED]), books, curves)
    receipt = dict(
        revision=BASE, signal=SIGNAL, scope="CONDITIONAL", authorization="NOT_GRANTED",
        submission="STOP", trading="STOP", transition_2020_03_02="STOP", FE_queue="STOP",
        FE_payment="UNKNOWN", actual_market_execution="UNKNOWN", actual_depth="UNKNOWN",
        actual_cash_credit="UNKNOWN", actual_spendable_cash="UNKNOWN", S09_M2="STOP", annual_risk_M="UNKNOWN",
        grid_rows=len(records), risk_rows=len(risks), threshold_rows=len(thresholds),
        risk_failures={model: sum(row["model"] == model and row["passes"] == "NO" for row in risks)
                       for model in MODELS},
        mark_checks=len(thresholds),
    )
    return risks, thresholds, budgets, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if root != HERE.parents[4]:
        parser.error("Укажи корень репозитория с этим run.py")
    manifest, raw = verified(root)
    sys.path.insert(0, str(root))
    risks, thresholds, budgets, receipt = assemble(manifest, raw)
    from research.hq_reviews.r29.results.sol_1.sources import table

    args.destination.mkdir(parents=True, exist_ok=False)
    (args.destination / "risk.csv").write_bytes(table(risks, RISK_FIELDS))
    (args.destination / "thresholds.csv").write_bytes(table(thresholds, tuple(thresholds[0])))
    (args.destination / "loss_budget.csv").write_bytes(table(budgets, tuple(budgets[0])))
    (args.destination / "receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n",
                                                   encoding="utf-8")


if __name__ == "__main__":
    main()
