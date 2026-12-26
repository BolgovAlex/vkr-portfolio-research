"""Дивидендные права, денежные результаты и квантильные потери на интервале R53."""

import argparse
import csv
import hashlib
import io
import json
import math
import sys
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

BASE_SHA = "da81ed8664120de9f526e0b257d3557efb3823b6"
HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
R53 = f"{HQ}/r53/inputs"
FORECAST = f"{HQ}/r21/market/2019-12-31/forecast.json"
SIGNAL, ENTRY, JAN, END = "2019-12-31", "2020-01-02", "2020-01-31", "2020-02-03"
SCOPE = "PREFIX_R25_R33"
MICRO = 1_000_000
MODELS = ("H", "B", "M", "I")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
FORECASTS = {"HIST": "history", "ML": "boosted_market"}
LEVELS = (Fraction(1, 20), Fraction(1, 2), Fraction(19, 20))
LEVEL_NAMES = ("Q05", "Q50", "Q95")
PRICE, PAID, EARNED, WRONG = "PRICE_ONLY", "PAID_ONLY", "EARNED", "WRONG_ENTRY_EX"


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP: {reason}")


class Sources:
    def __init__(self, root):
        self.root = root
        self.hashes = dict(reversed(line.split()) for line in (HERE / "inputs.sha256").read_text().splitlines())
        kit = self.table(f"{R53}/kit.csv")
        version = {row["path"]: row["sha256"] for row in kit}
        require(len(version) == len(kit) == 10 and not (self.hashes.keys() & version.keys()), "опись входов R53")
        self.hashes.update(version)

    def read(self, path):
        require(path in self.hashes, f"вход вне описи {path}")
        try:
            body = (self.root / path).read_bytes()
        except OSError as error:
            raise ValueError(f"STOP: недоступен вход {path}") from error
        require(hashlib.sha256(body).hexdigest() == self.hashes[path], f"хеш входа {path}")
        return body

    def table(self, path):
        return list(csv.DictReader(io.StringIO(self.read(path).decode("utf-8-sig"), newline="")))


class Asset(NamedTuple):
    sid: str
    symbol: str
    entry_cents: int
    jan_cents: int
    end_cents: int
    ex: str
    amount_micro: int
    scheduled: str

    @property
    def unit_entry_micro(self):
        return self.entry_cents * 10_000

    @property
    def price_return(self):
        return Fraction(self.end_cents - self.entry_cents, self.entry_cents)


class Holding(NamedTuple):
    shares: Fraction
    fee_micro: int


def load_inputs(sources):
    assets = []
    for index, row in enumerate(sources.table(f"{R53}/assets.csv")):
        sid, ex, paid = row["security_id"], row["ex"], row["scheduled"]
        require(row["scope"] == SCOPE and int(row["index0"]) == index, f"порядок выпусков {sid}")
        require(
            (ex and ENTRY <= ex <= END and paid and paid >= ex and int(row["amount_micro"]) > 0)
            or (not ex and not paid and not row["amount_micro"]), f"календарь {sid}",
        )
        asset = Asset(sid, row["symbol"], *(int(row[k]) for k in ("entry_cents", "jan_cents", "end_cents")),
                      ex, int(row["amount_micro"] or 0), paid)
        require(min(asset.entry_cents, asset.jan_cents, asset.end_cents) > 0, f"номинальная цена {sid}")
        assets.append(asset)
    require(len(assets) == len({asset.sid for asset in assets}) == 16
            and sum(bool(asset.ex) for asset in assets) == 5
            and sum(asset.ex == ENTRY for asset in assets) == 1, "16 выпусков, пять событий")

    holdings = {}
    raw = sources.table(f"{R53}/portfolio.csv")
    for row in raw:
        index = int(row["index0"])
        model, sid = row["model"], row["security_id"]
        key = model, sid
        require(model in MODELS[:3] and 0 <= index < len(assets) and sid == assets[index].sid
                and row["scope"] == SCOPE and key not in holdings, f"ключ позиции {key}")
        shares, fee = int(row["shares"]), int(row["fee_micro"])
        require(shares >= 0 and fee == shares * assets[index].entry_cents * 3, f"количество и комиссия {key}")
        holdings[key] = Holding(Fraction(shares), fee)
    require(len(raw) == len(holdings) == 48, "позиции H, B и M")
    for asset in assets:
        holdings["I", asset.sid] = Holding(Fraction(5_000 * MICRO, asset.unit_entry_micro), 0)

    raw_forecast = json.loads(sources.read(FORECAST))
    require(raw_forecast["signal"] == SIGNAL and raw_forecast["ids"] == [a.sid for a in assets], "сигнал и порядок прогноза")
    quantiles = {}
    for name, source in FORECASTS.items():
        rows = raw_forecast["forecasts"][source]
        require(len(rows) == len(assets), f"число выпусков прогноза {name}")
        converted = []
        for asset, nodes in zip(assets, rows):
            require(len(nodes) == 3 and all(type(v) in (float, int) and math.isfinite(v) for v in nodes)
                    and list(nodes) == sorted(nodes), f"узлы {name}/{asset.sid}")
            converted.append(tuple(Fraction.from_float(v) if type(v) is float else Fraction(v) for v in nodes))
        quantiles[name] = tuple(converted)
    return tuple(assets), holdings, quantiles


class Income(NamedTuple):
    earned: int
    paid: int
    open: int


def income_at(asset, date, wrongly_include_entry=False):
    eligible = ENTRY < asset.ex <= date or (wrongly_include_entry and asset.ex == ENTRY <= date)
    earned = asset.amount_micro if eligible else 0
    paid = earned if asset.scheduled and asset.scheduled <= date else 0
    return Income(earned, paid, earned - paid)


def income_tables(assets, holdings):
    totals, event_rows, checkpoints, entry_error = [], [], [], []
    sysco = next(a for a in assets if a.ex == ENTRY)
    for model in MODELS:
        for date in (JAN, END):
            earned = paid = current_price = fees = Fraction(0)
            for asset in assets:
                hold = holdings[model, asset.sid]
                per_share = income_at(asset, date)
                earned += per_share.earned * hold.shares
                paid += per_share.paid * hold.shares
                close = asset.jan_cents if date == JAN else asset.end_cents
                current_price += hold.shares * (close - asset.entry_cents) * 10_000
                fees += hold.fee_micro
                if asset.ex:
                    status = ("NO_RIGHT_AT_ENTRY" if asset.ex == ENTRY else "NOT_YET_EARNED" if asset.ex > date
                              else "PAID_CONDITIONAL" if asset.scheduled <= date else "OPEN")
                    event_rows.append(dict(
                        scope=SCOPE, model=model, date=date, security_id=asset.sid, symbol=asset.symbol,
                        ex=asset.ex, scheduled=asset.scheduled, shares=hold.shares, status=status,
                        announced_per_share_micro=asset.amount_micro,
                        earned_per_share_micro=per_share.earned, paid_per_share_micro=per_share.paid,
                        open_per_share_micro=per_share.open,
                        earned_micro=per_share.earned*hold.shares, paid_micro=per_share.paid*hold.shares,
                        open_micro=per_share.open*hold.shares, actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
                    ))
            totals.append(dict(scope=SCOPE, model=model, date=date, earned_micro=earned, paid_micro=paid,
                               open_micro=earned-paid, actual_credit="UNKNOWN", actual_spendability="UNKNOWN"))
            result = current_price + earned - fees
            checkpoints.append(dict(
                scope=SCOPE, model=model, date=date, price_micro=current_price, earned_micro=earned, fee_micro=fees,
                result_micro=result, nav_micro=100_000*MICRO+result,
            ))
            false = income_at(sysco, date, wrongly_include_entry=True)
            n = holdings[model, sysco.sid].shares
            entry_error.append(dict(
                scope=SCOPE, model=model, date=date, security_id=sysco.sid, symbol=sysco.symbol, shares=n,
                wrong_earned_delta_micro=false.earned*n, wrong_paid_delta_micro=false.paid*n,
                wrong_open_delta_micro=false.open*n, wrong_nav_delta_micro=false.earned*n,
            ))
    return totals, event_rows, checkpoints, entry_error


def pinball(observation, q, level):
    error = observation - q
    return (level - int(error < 0)) * error


def sign(value):
    return (value > 0) - (value < 0)


def coverage(observation, nodes):
    if observation < nodes[0]:
        return "BELOW"
    if observation > nodes[-1]:
        return "ABOVE"
    return "INSIDE"


def observations(assets):
    return {
        PRICE: tuple(a.price_return for a in assets),
        PAID: tuple(a.price_return + Fraction(income_at(a, END).paid, a.unit_entry_micro) for a in assets),
        EARNED: tuple(a.price_return + Fraction(income_at(a, END).earned, a.unit_entry_micro) for a in assets),
        WRONG: tuple(a.price_return + Fraction(income_at(a, END, True).earned, a.unit_entry_micro) for a in assets),
    }


def losses(outcomes, quantiles):
    return {
        name: tuple(
            tuple(pinball(y, q, level) for q, level in zip(nodes, LEVELS))
            for y, nodes in zip(outcomes, forecast)
        )
        for name, forecast in quantiles.items()
    }


def mean_losses(model_losses):
    means = tuple(sum(column, Fraction(0)) / len(model_losses) for column in zip(*model_losses))
    return (*means, sum(means, Fraction(0)) / len(means))


def rank_loss(gap):
    return "HIST" if gap > 0 else "ML" if gap < 0 else "TIE"


def score_tables(assets, quantiles):
    cases = observations(assets)
    scored = {case: losses(vector, quantiles) for case, vector in cases.items()}
    realized = cases[EARNED]
    reference = scored[EARNED]
    reference_gap = tuple(b-a for a, b in zip(mean_losses(reference["HIST"]), mean_losses(reference["ML"])))
    detail, covers, summary = [], [], []
    for case, vector in cases.items():
        scores = scored[case]
        for i, asset in enumerate(assets):
            y, yref = vector[i], realized[i]
            key = dict(scope=SCOPE, case=case, security_id=asset.sid, symbol=asset.symbol)
            for name in FORECASTS:
                nodes = quantiles[name][i]
                category = coverage(y, nodes)
                correct = coverage(yref, nodes)
                covers.append(dict(**key, forecast=name, observed=y, reference_y=yref,
                                   coverage=category, reference_coverage=correct, changed=category != correct))
            for j, level_name in enumerate(LEVEL_NAMES):
                q_h, q_m = (quantiles[name][i][j] for name in FORECASTS)
                loss_h, loss_m = (scores[name][i][j] for name in FORECASTS)
                gap_ref = reference["ML"][i][j] - reference["HIST"][i][j]
                gap = loss_m - loss_h
                detail.append(dict(
                    **key, level=level_name, quantile=LEVELS[j], observed=y, reference_y=yref, observed_minus_y=y-yref,
                    q_hist=q_h, q_ml=q_m, error_hist=y-q_h, error_ml=y-q_m,
                    hist_sign_change_vs_y=sign(y-q_h) != sign(yref-q_h),
                    ml_sign_change_vs_y=sign(y-q_m) != sign(yref-q_m),
                    loss_hist=loss_h, loss_ml=loss_m, ml_minus_hist=gap, reference_ml_minus_hist=gap_ref,
                    loss_advantage=rank_loss(gap), reference_loss_advantage=rank_loss(gap_ref),
                    loss_advantage_change_vs_y=sign(gap) != sign(gap_ref),
                ))
        hist = mean_losses(scores["HIST"])
        ml = mean_losses(scores["ML"])
        for level, a, b, delta in zip((*LEVEL_NAMES, "ALL"), hist, ml, reference_gap):
            summary.append(dict(
                scope=SCOPE, case=case, level=level, securities=len(assets), mean_hist=a, mean_ml=b,
                ml_minus_hist=b-a, reference_ml_minus_hist=delta, gap_bias_vs_y=b-a-delta, favored=rank_loss(b-a),
            ))
    return detail, covers, summary


def results(outcomes, assets, holdings):
    return {
        model: sum(
            holdings[model, asset.sid].shares * asset.unit_entry_micro * value - holdings[model, asset.sid].fee_micro
            for asset, value in zip(assets, outcomes)
        )
        for model in MODELS
    }


def event_subset_tables(assets, holdings, quantiles):
    events = tuple(sorted((a for a in assets if ENTRY < a.ex <= END), key=lambda a: (a.ex, a.sid)))
    require(len(events) == 4, "четыре права после входа")
    pair_names = tuple(f"{a}-{b}" for a, b in PAIRS)
    loss_names = tuple(f"LOSS_{name}" for name in (*LEVEL_NAMES, "ALL"))
    metrics = {name: "micro" for name in pair_names} | {name: "ratio" for name in loss_names}
    masks = tuple(tuple(a for bit, a in enumerate(events) if mask & (1 << bit)) for mask in range(1 << len(events)))
    rows, values = [], []
    for mask, included in enumerate(masks):
        returns = tuple(a.price_return + (Fraction(a.amount_micro, a.unit_entry_micro) if a in included else 0)
                        for a in assets)
        pnl = results(returns, assets, holdings)
        by_model = losses(returns, quantiles)
        hist, ml = (mean_losses(by_model[name]) for name in FORECASTS)
        deltas = {key: pnl[a]-pnl[b] for key, (a, b) in zip(pair_names, PAIRS)}
        deltas.update({key: b-a for key, a, b in zip(loss_names, hist, ml)})
        values.append(deltas)
        rows.append(dict(
            scope=SCOPE, mask=mask, included_count=len(included), included_symbols=" ".join(a.symbol for a in included) or "EMPTY",
            **{f"result_{model}_micro": value for model, value in pnl.items()},
            **{f"{name.replace('-', '_')}_{unit}": deltas[name] for name, unit in metrics.items()},
        ))
    return events, rows, values, metrics


def effect_fields(unit, **values):
    return {f"{key}_{unit}": value for key, value in values.items()}


def robustness_tables(events, values, metrics):
    last = len(values)-1
    ranges, pivots, deltas = [], [], []
    for metric, unit in metrics.items():
        series = [row[metric] for row in values]
        base = sign(series[-1])
        low = min(range(len(series)), key=lambda m: (series[m], m))
        high = min(range(len(series)), key=lambda m: (-series[m], m))
        strict = [m for m, score in enumerate(series) if sign(score)*base < 0]
        ties = [m for m, score in enumerate(series) if score == 0]
        first_flip = min(strict, key=lambda m: ((last ^ m).bit_count(), m), default=None)
        nearest_tie = min(ties, key=lambda m: ((last ^ m).bit_count(), m), default=None)
        ranges.append(dict(
            scope=SCOPE, metric=metric, unit=unit,
            positive_masks=sum(x > 0 for x in series), negative_masks=sum(x < 0 for x in series),
            equal_masks=len(ties), strict_reversal_from_full_masks=len(strict),
            min_mask=low, max_mask=high, nearest_tie_mask=nearest_tie, first_strict_reversal_mask=first_flip,
            minimum_omissions_for_strict_reversal=(last ^ first_flip).bit_count() if first_flip is not None else None,
            **effect_fields(unit, price_only=series[0], full=series[-1], minimum=series[low], maximum=series[high]),
        ))
        for bit, event in enumerate(events):
            flag = 1 << bit
            backgrounds = [m for m in range(len(values)) if not m & flag]
            changed = [m for m in backgrounds if sign(series[m]) != sign(series[m | flag])]
            strict_pivots = sum(sign(series[m])*sign(series[m | flag]) < 0 for m in backgrounds)
            witness = min(changed, key=lambda m: (m.bit_count(), m), default=None)
            pivots.append(dict(
                scope=SCOPE, metric=metric, unit=unit, bit_index0=bit, symbol=event.symbol, ex=event.ex,
                backgrounds=len(backgrounds), change_backgrounds=len(changed), strict_flip_backgrounds=strict_pivots,
                changes_when_added_to_empty=0 in changed, changes_when_removed_from_full=(last ^ flag) in changed,
                witness_before_mask=witness, witness_after_mask=witness | flag if witness is not None else None,
                **effect_fields(unit, witness_before=series[witness] if witness is not None else None,
                                witness_after=series[witness | flag] if witness is not None else None),
            ))
    for bit, event in enumerate(events):
        flag = 1 << bit
        deltas.append(dict(
            scope=SCOPE, bit_index0=bit, security_id=event.sid, symbol=event.symbol,
            ex=event.ex, scheduled=event.scheduled, amount_per_share_micro=event.amount_micro,
            **{f"{name.replace('-', '_')}_effect_{unit}": values[flag][name]-values[0][name] for name, unit in metrics.items()},
        ))
    return ranges, pivots, deltas


def write_csv(path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    assets, holdings, quantiles = load_inputs(Sources(args.root))
    income, event_income, checkpoints, entry_error = income_tables(assets, holdings)
    detail, covers, summary = score_tables(assets, quantiles)
    events, masks, series, metrics = event_subset_tables(assets, holdings, quantiles)
    ranges, pivots, deltas = robustness_tables(events, series, metrics)
    end = {r["model"]: r["result_micro"] for r in checkpoints if r["date"] == END}
    require(all(end[m] == masks[-1][f"result_{m}_micro"] for m in MODELS), "сверка денежного результата")
    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "выходная папка должна быть пустой")
    for name, rows in (
        ("income", income), ("event_income", event_income), ("checkpoints", checkpoints), ("entry_error", entry_error),
        ("scores", detail), ("coverage", covers), ("score_summary", summary), ("masks", masks),
        ("bounds", ranges), ("pivots", pivots), ("event_effects", deltas),
    ):
        write_csv(args.output / f"{name}.csv", rows)

    sys.path.insert(0, str(HERE))
    from figure import write_figure

    write_figure(args.output / "rights_effects.svg", deltas, series[0], series[-1])
    status = dict(
        scope=SCOPE, base_sha=BASE_SHA, signal=SIGNAL, entry=ENTRY, end=END,
        submission="STOP", S09_M2="STOP", annual_slots_not_granted=72,
        market_coverage="UNKNOWN", actual_execution="UNKNOWN", actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
        training_target_identity="UNKNOWN", label="NOMINAL_PLUS_EARNED_APPROXIMATION",
    )
    (args.output / "status.json").write_text(json.dumps(status, sort_keys=True, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
