from dataclasses import dataclass
from datetime import date
from fractions import Fraction


SCOPE = "PREFIX_R25_R33"
SIGNAL = "2019-12-31"
ENTER = date(2020, 1, 2)
JAN31 = date(2020, 1, 31)
END = date(2020, 2, 3)
CENT = 10_000
MICRO = 1_000_000
START_NAV = 100_000 * MICRO
INDEX_ALLOCATION = 5_000 * MICRO
BOOKS = ("H", "B", "M", "I")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
VERSIONS = ("once", "separate")
SCENARIOS = 60


class DataError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise DataError(message)


@dataclass(frozen=True)
class Asset:
    index: int
    security: str
    symbol: str
    entry: int
    january: int
    end: int
    jan_right: int
    end_right: int

    @property
    def proxy_return(self):
        return Fraction(self.end - self.entry + self.end_right, self.entry)


def read_assets(rows):
    assets = []
    for row in rows:
        key = row["security_id"]
        index = int(row["index0"])
        require(row["scope"] == SCOPE and key and row["symbol"] and index >= 0,
                f"Граница выпуска {key}")
        entry, jan, end = [int(row[field]) * CENT
                           for field in ("entry_cents", "jan_cents", "end_cents")]
        require(min(entry, jan, end) > 0, f"Неположительная оценка выпуска {key}")
        jan_right = end_right = 0
        if row["ex"]:
            ex = date.fromisoformat(row["ex"])
            amount = int(row["amount_micro"])
            scheduled = date.fromisoformat(row["scheduled"])
            require(amount >= 0 and scheduled >= ex, f"Сумма или дата права {key}")
            if ENTER < ex <= END:
                end_right = amount
                if ex <= JAN31:
                    jan_right = amount
        else:
            require(not row["amount_micro"] and not row["scheduled"], f"Право без даты {key}")
        assets.append(Asset(index, key, row["symbol"], entry, jan, end, jan_right, end_right))
    assets.sort(key=lambda asset: asset.index)
    require([a.index for a in assets] == list(range(16))
            and len({a.security for a in assets}) == len(assets), "Сетка 16 выпусков")
    return assets


def read_holdings(rows, assets):
    lookup = {a.security: a for a in assets}
    positions = {}
    for row in rows:
        book, security = row["model"], row["security_id"]
        key = book, security
        asset = lookup[security]
        require(key not in positions and row["scope"] == SCOPE
                and int(row["index0"]) == asset.index, f"Ключ или порядок позиции {key}")
        shares, fee = int(row["shares"]), int(row["fee_micro"])
        require(shares >= 0 and fee >= 0 and (shares > 0 or fee == 0),
                f"Количество или комиссия {key}")
        positions[key] = shares, fee
    require(positions.keys() == {(b, a.security) for b in BOOKS[:-1] for a in assets},
            "Ожидаются 48 позиций трех книг")
    return positions


def exact(number):
    require(type(number) in (float, int), "Ожидается числовой узел или сценарий")
    return Fraction.from_float(number) if isinstance(number, float) else Fraction(number)


def read_scenarios(assets, forecast, matrices):
    require(forecast["signal"] == SIGNAL and forecast["weight"] == "1/60"
            and forecast["ids"] == [a.security for a in assets], "Сигнал или порядок сценариев")
    means = {}
    nodes = {}
    for label, name in (("HIST", "history"), ("ML", "boosted_market")):
        quantiles = [tuple(map(exact, row)) for row in forecast["forecasts"][name]]
        require(len(quantiles) == len(assets)
                and all(len(q) == 3 and tuple(sorted(q)) == q for q in quantiles),
                f"Узлы прогноза {label}")
        nodes[label] = quantiles
        for version in VERSIONS:
            rows = matrices[label][version]["rows"]
            require(len(rows) == SCENARIOS and all(len(row) == len(assets) for row in rows),
                    f"Матрица сценариев {(label, version)}")
            means[label, version] = [sum(map(exact, column), Fraction()) / SCENARIOS
                                     for column in zip(*rows, strict=True)]
    return means, nodes


MONEY_FIELDS = (
    "entry_micro", "fee_micro", "price_micro", "rights_micro", "result_micro",
    "jan_price_micro", "jan_rights_micro", "jan_result_micro",
    "last_price_micro", "last_rights_micro", "last_result_micro",
)


def line_item(book, asset, shares, fee):
    entry = shares * asset.entry
    jan_price = shares * (asset.january - asset.entry)
    last_price = shares * (asset.end - asset.january)
    jan_right = shares * asset.jan_right
    last_right = shares * (asset.end_right - asset.jan_right)
    jan_result = jan_price + jan_right - fee
    last_result = last_price + last_right
    return {
        "model": book, "index0": asset.index, "security_id": asset.security,
        "symbol": asset.symbol, "shares": shares, "entry_micro": entry, "fee_micro": fee,
        "price_micro": jan_price + last_price, "rights_micro": jan_right + last_right,
        "result_micro": jan_result + last_result,
        "jan_price_micro": jan_price, "jan_rights_micro": jan_right, "jan_result_micro": jan_result,
        "last_price_micro": last_price, "last_rights_micro": last_right,
        "last_result_micro": last_result, "scope": SCOPE,
    }


def account(assets, holdings):
    accounts, details = [], []
    for book in BOOKS:
        positions = [line_item(book, a, *(holdings[book, a.security] if book != "I"
                                         else (Fraction(INDEX_ALLOCATION, a.entry), 0)))
                     for a in assets]
        sums = {field: sum(p[field] for p in positions) for field in MONEY_FIELDS}
        require(sums["result_micro"] == sums["price_micro"] + sums["rights_micro"] - sums["fee_micro"],
                f"Баланс результата {book}")
        accounts.append({
            "model": book, **{field: sums[field] for field in MONEY_FIELDS[:5]},
            "nav_micro": START_NAV + sums["result_micro"],
            **{field: sums[field] for field in MONEY_FIELDS[5:]},
            "jan_nav_micro": START_NAV + sums["jan_result_micro"], "scope": SCOPE,
        })
        details.extend(positions)
    return accounts, details


def realized_pairs(details):
    positions = {(row["model"], row["security_id"]): row for row in details}
    securities = [row["security_id"] for row in details if row["model"] == BOOKS[0]]
    pairs, contributions = [], []
    for left, right in PAIRS:
        name = f"{left}-{right}"
        batch = []
        for security in securities:
            l, r = positions[left, security], positions[right, security]
            batch.append({
                "pair": name, "index0": l["index0"], "security_id": security, "symbol": l["symbol"],
                "left_shares": l["shares"], "right_shares": r["shares"],
                **{field: l[field] - r[field] for field in MONEY_FIELDS}, "scope": SCOPE,
            })
        total = {field: sum(row[field] for row in batch) for field in MONEY_FIELDS}
        result, january = total["result_micro"], total["jan_result_micro"]
        last = total["last_result_micro"]
        require(january + last == result, f"Последняя сессия {name}")
        pairs.append({
            "pair": name, **total,
            "last_share_of_final": Fraction(last, result) if result else "",
            "sign_changed": "YES" if january * result < 0 else "NO", "scope": SCOPE,
        })
        contributions.extend(batch)
    return pairs, contributions


def bridge_terms(history, ml, observed):
    h_error = observed - history
    ml_error = observed - ml
    return {
        "hist_micro": history, "ml_micro": ml, "observed_micro": observed,
        "hist_to_ml_micro": ml - history, "ml_to_observed_micro": ml_error,
        "ml_to_hist_micro": history - ml, "hist_to_observed_micro": h_error,
        "hist_abs_error_micro": abs(h_error), "ml_abs_error_micro": abs(ml_error),
        "ml_abs_error_reduction_micro": abs(h_error) - abs(ml_error),
    }


def verdict(change):
    if change > 0:
        return "BETTER"
    if change < 0:
        return "WORSE"
    return "EQUAL"


def forecast_bridges(assets, realized, means, nodes):
    totals, contributions = [], []
    for left, right in PAIRS:
        name = f"{left}-{right}"
        positions = [row for row in realized if row["pair"] == name]
        for version in VERSIONS:
            batch = []
            for asset, row in zip(assets, positions, strict=True):
                i = asset.index
                entry_gap, fee_gap = row["entry_micro"], row["fee_micro"]
                hist = entry_gap * means["HIST", version][i] - fee_gap
                ml = entry_gap * means["ML", version][i] - fee_gap
                values = bridge_terms(hist, ml, row["result_micro"])
                batch.append({
                    "pair": name, "rounding": version, "index0": i, "security_id": asset.security,
                    "symbol": asset.symbol, "entry_gap_micro": entry_gap, "fee_gap_micro": fee_gap,
                    "proxy_return": asset.proxy_return,
                    "hist_q50": nodes["HIST"][i][1], "ml_q50": nodes["ML"][i][1],
                    "hist_mean_return": means["HIST", version][i],
                    "ml_mean_return": means["ML", version][i], **values,
                    "ml_abs_error_verdict": verdict(values["ml_abs_error_reduction_micro"]),
                    "scope": SCOPE,
                })
            values = bridge_terms(*(sum(row[f"{kind}_micro"] for row in batch)
                                    for kind in ("hist", "ml", "observed")))
            h_gross, ml_gross = [sum(r[f"{kind}_abs_error_micro"] for r in batch)
                                 for kind in ("hist", "ml")]
            totals.append({
                "pair": name, "rounding": version, **values,
                "hist_sum_abs_asset_errors_micro": h_gross,
                "ml_sum_abs_asset_errors_micro": ml_gross,
                "hist_cancelled_abs_error_micro": h_gross - values["hist_abs_error_micro"],
                "ml_cancelled_abs_error_micro": ml_gross - values["ml_abs_error_micro"],
                "ml_sum_abs_asset_reduction_micro": h_gross - ml_gross,
                "assets_better": sum(r["ml_abs_error_verdict"] == "BETTER" for r in batch),
                "assets_worse": sum(r["ml_abs_error_verdict"] == "WORSE" for r in batch),
                "assets_equal": sum(r["ml_abs_error_verdict"] == "EQUAL" for r in batch),
                "scope": SCOPE,
            })
            contributions.extend(batch)
    return totals, contributions


def factor_bridge(accounts, details, means):
    results = {row["model"]: row["result_micro"] for row in accounts}
    positions = {b: [row for row in details if row["model"] == b] for b in ("H", "B")}
    observed_gap = results["B"] - results["H"]
    rows = []
    for version in VERSIONS:
        def expected(book, source):
            return sum(pos["entry_micro"] * rate - pos["fee_micro"]
                       for pos, rate in zip(positions[book], means[source, version], strict=True))

        hh, bh = expected("H", "HIST"), expected("B", "HIST")
        hm, bm = expected("H", "ML"), expected("B", "ML")
        port_first, forecast_second = bh - hh, bm - bh
        forecast_first, port_second = hm - hh, bm - hm
        interaction = port_second - port_first
        port_average = (port_first + port_second) / 2
        forecast_average = (forecast_first + forecast_second) / 2
        h_error, b_error = results["H"] - hh, results["B"] - bm
        forecast_gap = bm - hh
        require(port_average + forecast_average == forecast_gap
                and forecast_second - forecast_first == interaction
                and forecast_gap + b_error - h_error == observed_gap, "Мост двух факторов")
        rows.append({
            "rounding": version, "h_hist_micro": hh, "b_hist_micro": bh,
            "h_ml_micro": hm, "b_ml_micro": bm, "forecast_gap_micro": forecast_gap,
            "portfolio_first_micro": port_first, "forecast_second_micro": forecast_second,
            "forecast_first_micro": forecast_first, "portfolio_second_micro": port_second,
            "interaction_micro": interaction, "portfolio_average_micro": port_average,
            "forecast_average_micro": forecast_average, "h_error_micro": h_error,
            "b_error_micro": b_error, "error_gap_micro": b_error - h_error,
            "observed_gap_micro": observed_gap, "scope": SCOPE,
        })
    return rows
