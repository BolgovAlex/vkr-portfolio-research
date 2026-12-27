"""Права, выплаты и денежные остатки по сохраненным журналам R77."""

import argparse
import csv
from dataclasses import dataclass
from fractions import Fraction
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path


BASE_SHA = "b212f4b1cd87c72b07c805b5fd9db9b253133f83"
R77 = Path("research/hq_reviews/r77")
M04 = R77 / "m04"
RECORD = M04 / "record"
CALENDAR = Path("research/hq_reviews/r71/layout/sessions.csv")
REGIMES = ("0", "1", "2")
MODELS = ("H", "B", "M")
MICRO = 1_000_000
CENT_MICRO = 10_000
START_MICRO = 100_000 * MICRO
END = "2020-12-30"
CATEGORIES = ("common", "B_only", "H_only", "zero")
FLOW_FIELDS = ("earned_micro", "paid_micro", "open_micro")
ACTUAL_FIELDS = ("actual_payment_amount_micro", "actual_payment_date", "actual_spendability")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


class Sources:
    def __init__(self, root):
        self.root = root
        manifest = (root / R77 / "role.sha256").read_bytes()
        self.pinned = {
            path: digest
            for digest, path in (line.split(maxsplit=1) for line in manifest.decode().splitlines())
        }
        self.hashes = {(R77 / "role.sha256").as_posix(): sha256(manifest).hexdigest()}

    def read(self, path, journal_hash=None):
        data = (self.root / path).read_bytes()
        key = path.as_posix()
        digest = sha256(data).hexdigest()
        require(digest == self.pinned[key], f"role hash mismatch: {path}")
        if journal_hash is not None:
            require(digest == journal_hash, f"journal hash mismatch: {path}")
        self.hashes[key] = digest
        return data

    def csv(self, path):
        return list(csv.DictReader(io.StringIO(self.read(path).decode("utf-8"), newline="")))


@dataclass
class Journal:
    regime: str
    model: str
    status: str
    weight: str
    closes: dict
    opening: dict
    earned: dict
    paid: dict
    final_payload: dict
    local: dict | None


def key_of(row):
    return row["security_id"], row["origin"]


def rows_by_key(rows):
    by_key = {key_of(row): row for row in rows}
    require(len(by_key) == len(rows), "duplicate security and origin")
    return by_key


def extract(regime, model, journal, path, calendar):
    observations = journal["observations"]
    expected = calendar[:int(path["sessions"])]
    require(
        [(o["signal"], o["date"]) for o in observations] == expected
        and len(expected) == int(path["sessions"]) and bool(observations),
        f"calendar disagrees: {regime}/{model}",
    )
    prior = journal["initial"]
    require(
        prior["date"] == "2019-12-31" and prior["model"] == model
        and prior["cash_micro"] == prior["nav_micro"] == START_MICRO
        and not (prior["rights"] or prior["unsettled"] or prior["stock"]),
        f"initial boundary disagrees: {regime}/{model}",
    )
    earned, paid, pending = {}, {}, {}
    closes, opening = {}, {}
    for observation in observations:
        date = observation["date"]
        payload = observation["record"]["payload"]
        income, advance = payload["income"], payload["advance"]
        close = advance["account"]
        require(
            all(income[field] == "UNKNOWN" for field in ACTUAL_FIELDS)
            and payload["market"]["actual_cash_available"] == "UNKNOWN",
            f"actual evidence status disagrees: {regime}/{model}/{date}",
        )
        opening[date] = prior
        for row in income["earned"]:
            key = key_of(row)
            shares = prior["stock"].get(key[0], 0)
            amount = row["amount_micro"]
            require(
                key[1] == date and date <= row["planned"] and key not in earned
                and amount >= 0 and (amount == 0 or shares > 0),
                f"invalid earned event: {regime}/{model}/{key}",
            )
            earned[key] = {**row, "shares": shares}
            pending[key] = row
        for row in income["paid"]:
            key = key_of(row)
            require(
                pending.get(key) == row and row["planned"] <= date,
                f"paid right does not match open right: {regime}/{model}/{key}",
            )
            del pending[key]
            paid[key] = {**row, "posting_date": date}
        for field in ("earned", "paid"):
            amount = sum(row["amount_micro"] for row in income[field])
            require(
                amount == income[f"{field}_micro"] == advance[f"{field}_micro"],
                f"conditional cash flow disagrees: {regime}/{model}/{date}/{field}",
            )
        require(
            close["date"] == date and close["model"] == model
            and rows_by_key(close["rights"]) == pending == rows_by_key(income["rights"]),
            f"rights balance disagrees: {regime}/{model}/{date}",
        )
        closes[date] = close
        prior = close

    last_date = observations[-1]["date"]
    require(
        last_date == path["last_verified"] and prior["nav_micro"] == int(path["last_nav_micro"]),
        f"verified boundary disagrees: {regime}/{model}",
    )
    local = journal.get("local")
    if path["status"] == "COMPLETE":
        require(
            local is None and last_date == END and len(closes) == len(calendar)
            and journal["end"]["account"] == prior and int(path["terminal_micro"]) == prior["nav_micro"],
            f"terminal boundary disagrees: {regime}/{model}",
        )
    else:
        require(
            path["status"] == "REQUIRED_EXIT" and local is not None and "end" not in journal
            and local["reason"] == "REQUIRED_EXIT" and local["status"] == "UNKNOWN"
            and local["blocked_at"] == local["last_verified"] == last_date
            and local["completed"] == len(closes) and local["terminal_micro"] is None
            and not path["terminal_micro"],
            f"stop boundary disagrees: {regime}/{model}",
        )

    book = Journal(regime, model, path["status"], path["weight"], closes, opening, earned, paid, payload, local)
    totals = flow_at(book, last_date)
    require(
        all(totals[field] == int(path[field]) for field in FLOW_FIELDS),
        f"published cash flow totals disagree: {regime}/{model}",
    )
    return book


def flow_at(book, cutoff):
    earned = sum(row["amount_micro"] for row in book.earned.values() if row["origin"] <= cutoff)
    paid = sum(row["amount_micro"] for row in book.paid.values() if row["posting_date"] <= cutoff)
    opened = sum(row["amount_micro"] for row in book.closes[cutoff]["rights"])
    require(earned - paid == opened, f"integrated rights balance disagrees: {book.regime}/{book.model}/{cutoff}")
    return {"earned_micro": earned, "paid_micro": paid, "open_micro": opened}


def account_value(account):
    stock = sum(
        shares * account["marks_cents"][security] * CENT_MICRO
        for security, shares in account["stock"].items()
    )
    components = {
        "stock_micro": stock,
        "cash_micro": account["cash_micro"],
        "unsettled_micro": sum(row["amount_micro"] for row in account["unsettled"]),
        "rights_micro": sum(row["amount_micro"] for row in account["rights"]),
    }
    nav = account["nav_micro"]
    require(sum(components.values()) == nav, f"NAV components disagree: {account['model']}/{account['date']}")
    return {**components, "nav_micro": nav}


def earned_keys(book, cutoff):
    return {key for key, row in book.earned.items() if row["origin"] <= cutoff}


def event_side(book, key, cutoff):
    received = book.earned.get(key)
    posted = book.paid.get(key)
    conditional_date = posted["posting_date"] if posted and posted["posting_date"] <= cutoff else None
    earned = received["amount_micro"] if received else 0
    paid = posted["amount_micro"] if conditional_date else 0
    return {
        "pre_close_shares": book.opening[key[1]]["stock"].get(key[0], 0),
        "post_close_shares": book.closes[key[1]]["stock"].get(key[0], 0),
        "recorded": received is not None,
        "planned": received["planned"] if received else None,
        "conditional_posting_date": conditional_date,
        "earned_micro": earned,
        "paid_micro": paid,
        "open_micro": earned - paid,
    }


def classify_event(b, h):
    b_amount, h_amount = b["earned_micro"], h["earned_micro"]
    if not (b_amount or h_amount):
        return "zero", None
    b_shares, h_shares = b["pre_close_shares"], h["pre_close_shares"]
    rates = {Fraction(amount, shares) for amount, shares in ((b_amount, b_shares), (h_amount, h_shares)) if shares}
    require(len(rates) == 1, "same event has different implied amounts per share")
    rate = rates.pop()
    require(
        b_amount == b_shares * rate and h_amount == h_shares * rate,
        "event amounts do not match pre-close holdings",
    )
    category = "common" if b_shares and h_shares else "B_only" if b_shares else "H_only"
    return category, str(rate)


def attribute_event(b_book, h_book, key, cutoff):
    b, h = event_side(b_book, key, cutoff), event_side(h_book, key, cutoff)
    dates = {side["planned"] for side in (b, h) if side["planned"] is not None}
    require(len(dates) == 1, f"incompatible planned terms: {key}")
    category, rate = classify_event(b, h)
    differences = {f"delta_{field}": b[field] - h[field] for field in FLOW_FIELDS}
    return {
        "security_id": key[0],
        "origin": key[1],
        "planned": next(iter(dates)),
        "category": category,
        "micro_per_share": rate,
        "B": b,
        "H": h,
        **differences, **flow_bp(differences),
    }


def top_events(events, field):
    active = (row for row in events if row[field] != 0)
    return sorted(active, key=lambda row: (-abs(row[field]), row["security_id"], row["origin"]))[:3]


def compare_at(books, cutoff, scope):
    b, h = books["B"], books["H"]
    flows = {model: flow_at(book, cutoff) for model, book in books.items()}
    keys = sorted(earned_keys(b, cutoff) | earned_keys(h, cutoff))
    events = [attribute_event(b, h, key, cutoff) for key in keys]
    categories = {}
    differences = {f"delta_{field}": flows["B"][field] - flows["H"][field] for field in FLOW_FIELDS}
    for category in CATEGORIES:
        selected = [row for row in events if row["category"] == category]
        sums = {field: sum(row[field] for row in selected) for field in differences}
        categories[category] = {"events": len(selected), **sums, **flow_bp(sums)}
    require(
        all(sum(item[field] for item in categories.values()) == value for field, value in differences.items()),
        f"event attribution disagrees: {b.regime}/{cutoff}",
    )
    return {
        "scope": scope, "regime": b.regime, "date": cutoff, "flows": flows,
        "B_minus_H": {**differences, **flow_bp(differences)}, "by_category": categories,
        "top_earned": top_events(events, "delta_earned_micro"),
        "top_open": top_events(events, "delta_open_micro"),
    }, events


def dated_sales(fills, date):
    return [
        {
            "security_id": row["security_id"], "origin": date, "release": row["release"],
            "amount_micro": -row["filled"] * row["price_cents"] * CENT_MICRO - row["fee_micro"],
        }
        for row in fills if row["filled"] < 0
    ]


def stop_account(book, exit_rows):
    date = book.local["last_verified"]
    payload = book.final_payload
    close = book.closes[date]
    prior = book.opening[date]
    decomposition = account_value(close)
    fills = payload["market"]["fills"]
    orders = {row["security_id"]: row for row in payload["orders"]}
    failed = {
        row["security_id"]: row for row in fills if row["required_exit"] and row["change"] < 0 and row["filled"] == 0
    }
    advance = payload["advance"]
    keys = [row["security_id"] for row in exit_rows]
    require(
        advance["continuation"]["status"] == "STOP"
        and set(keys) == set(failed) == set(book.local["evidence"]) == set(advance["unfilled_exits"])
        and len(keys) == len(failed) == len(set(keys)) > 0,
        f"stop evidence disagrees: {book.regime}/{book.model}",
    )

    income = payload["income"]
    recognized = [row for row in income["earned"] if row["amount_micro"] > 0]
    receivables = rows_by_key(close["unsettled"])
    refusals = []
    for row in exit_rows:
        security = row["security_id"]
        fill, order = failed[security], orders[security]
        shares = int(row["shares"])
        mark = close["marks_cents"][security]
        retained = shares * mark * CENT_MICRO
        require(
            row["date"] == date and shares > 0
            and fill["change"] == order["change"] == -shares and order["required_exit"]
            and order["held"] == prior["stock"][security] == close["stock"][security] == shares
            and fill["price_cents"] == mark == int(row["close_cents"]) < int(row["limit_cents"]) == order["limit_cents"]
            and fill["fee_micro"] == 0 and fill["release"] is None
            and (security, date) not in receivables and retained == int(row["holding_at_close_micro"]),
            f"refused sale moved quantity, cash or receivables: {book.regime}/{book.model}/{security}",
        )
        refusals.append({
            "security_id": security, "signal": row["signal"], "retained_shares": shares,
            "close_cents": mark, "limit_cents": order["limit_cents"], "retained_micro": retained,
            "trade_cash_micro": 0, "new_unsettled_micro": 0, "fee_micro": 0,
            "same_issue_earned_micro": sum(item["amount_micro"] for item in recognized if item["security_id"] == security),
        })

    sales = dated_sales(fills, date)
    require(
        all(row["release"] is not None and row["release"] >= date for row in sales),
        f"settlement date missing: {book.regime}/{book.model}/{date}",
    )
    previous_and_new = [*prior["unsettled"], *sales]
    settling = sum(row["amount_micro"] for row in previous_and_new if row["release"] <= date)
    carried = [row for row in previous_and_new if row["release"] > date]
    require(rows_by_key(carried) == receivables, f"unsettled sales disagree: {book.regime}/{book.model}/{date}")
    buys = sum(row["filled"] * row["price_cents"] * CENT_MICRO + row["fee_micro"] for row in fills if row["filled"] > 0)
    require(
        prior["cash_micro"] + settling + income["paid_micro"] - buys == close["cash_micro"],
        f"stop-day cash flow disagrees: {book.regime}/{book.model}/{date}",
    )
    return {
        "regime": book.regime, "model": book.model, "date": date, "continuation": "STOP",
        "terminal_status": "UNKNOWN", "terminal_micro": None, "values": decomposition,
        "cash_bridge": {
            "opening_cash_micro": prior["cash_micro"], "settled_sale_proceeds_micro": settling,
            "conditional_payments_micro": income["paid_micro"], "buys_with_fee_micro": buys,
        },
        "refused": refusals, "executed_sales": sales,
        "recorded_earned_count": len(income["earned"]), "positive_earned": recognized,
        "positive_open_rights": [row for row in close["rights"] if row["amount_micro"] > 0],
    }


def basis_points(micro):
    return str(Fraction(micro * 10_000, START_MICRO))


def flow_bp(differences):
    return {f"{field.removesuffix('_micro')}_bp": basis_points(amount) for field, amount in differences.items()}


def terminal_view(book):
    close = book.closes[END]
    value = account_value(close)
    rights = value["rights_micro"]
    rows = sorted(
        (row for row in close["rights"] if row["amount_micro"] > 0),
        key=lambda row: (row["planned"], row["security_id"], row["origin"]),
    )
    return {
        **value, "payment_only_nav_micro": value["nav_micro"] - rights,
        "positive_open_rights": rows, "open_rows_including_zero": len(close["rights"]),
    }


def compare_terminal(b_book, h_book):
    b, h = terminal_view(b_book), terminal_view(h_book)
    accrual_gap = b["nav_micro"] - h["nav_micro"]
    paid_gap = b["payment_only_nav_micro"] - h["payment_only_nav_micro"]
    effect = paid_gap - accrual_gap
    return {
        "regime": b_book.regime, "regime_weight": b_book.weight, "date": END, "B": b, "H": h,
        "accrual_gap_micro": accrual_gap, "payment_only_gap_micro": paid_gap,
        "payment_only_minus_accrual_micro": effect,
        "accrual_gap_bp": basis_points(accrual_gap), "payment_only_gap_bp": basis_points(paid_gap),
        "payment_only_minus_accrual_bp": basis_points(effect),
    }


def read_study(root):
    sources = Sources(root)
    manifest = json.loads(sources.read(RECORD / "manifest.json"))
    calendar = [(row["signal"], row["date"]) for row in sources.csv(CALENDAR)]
    require(len(calendar) == 252 and calendar[-1][1] == END, "unexpected calendar horizon")
    path_rows = [row for row in sources.csv(M04 / "paths.csv") if row["stage"] == "year"]
    paths = {(row["regime"], row["model"]): row for row in path_rows}
    require(len(paths) == len(path_rows) == len(REGIMES) * len(MODELS), "year paths are incomplete or repeated")
    exits = sources.csv(M04 / "exits.csv")
    books = {}
    for regime in REGIMES:
        for model in MODELS:
            filename = f"{regime}_year_{model}.json.gz"
            saved = json.loads(gzip.decompress(sources.read(RECORD / filename, manifest[filename])))
            books[regime, model] = extract(regime, model, saved, paths[regime, model], calendar)
    return books, exits, {"base_commit": BASE_SHA, "sha256": sources.hashes}


def summarize(books, exits):
    comparisons, audit_rows = [], []
    for regime in REGIMES:
        group = {model: books[regime, model] for model in MODELS}
        cutoff = min(next(reversed(book.closes)) for book in group.values())
        comparison, events = compare_at(group, cutoff, "common")
        comparisons.append(comparison)
        audit_rows.extend((comparison, event) for event in events)
    complete = {model: books["2", model] for model in ("H", "B")}
    require(all(book.status == "COMPLETE" for book in complete.values()), "two complete paths are required")
    comparison, events = compare_at(complete, END, "terminal")
    comparisons.append(comparison)
    audit_rows.extend((comparison, event) for event in events)

    stops = [
        stop_account(book, [row for row in exits if (row["regime"], row["model"]) == key])
        for key, book in books.items() if book.local is not None
    ]
    n_refused = sum(len(stop["refused"]) for stop in stops)
    require(n_refused == len(exits), "exit table contains unmatched rows")
    flows = [
        {"regime": regime, "model": model, "status": book.status, "last_verified": next(reversed(book.closes)),
         "weight": book.weight, "terminal_micro": book.closes[END]["nav_micro"] if book.status == "COMPLETE" else None}
        for (regime, model), book in books.items()
    ]
    payment_shifts = [
        {"regime": regime, "model": model, **row}
        for (regime, model), book in books.items() for row in book.paid.values()
        if row["amount_micro"] > 0 and row["planned"] != row["posting_date"]
    ]
    summary = {
        "experiment": "US_2020_M04_JOINT_01",
        "scope": "SAVED_CONDITIONAL_US_DEVELOPMENT_JOURNALS",
        "start_micro": START_MICRO, "micro_per_usd": MICRO,
        "comparisons": comparisons,
        "stops": stops,
        "stop_counts": {
            "paths": len(stops), "refusals": n_refused,
            "paths_with_positive_earned": sum(bool(stop["positive_earned"]) for stop in stops),
            "paths_with_zero_only_earned": sum(
                stop["recorded_earned_count"] > 0 and not stop["positive_earned"] for stop in stops
            ),
            "paths_with_no_earned_rows": sum(stop["recorded_earned_count"] == 0 for stop in stops),
            "refusals_with_same_issue_positive_earned": sum(
                exit_row["same_issue_earned_micro"] > 0 for stop in stops for exit_row in stop["refused"]
            ),
            "new_proceeds_micro_from_refused_sales": sum(
                row["trade_cash_micro"] + row["new_unsettled_micro"] for stop in stops for row in stop["refused"]
            ),
        },
        "terminal_pair": compare_terminal(complete["B"], complete["H"]),
        "positive_conditional_posting_date_differences": payment_shifts,
        "paths": flows,
        "actual_evidence_checked_closes": sum(len(book.closes) for book in books.values()),
        **dict.fromkeys((*ACTUAL_FIELDS, "actual_cash_available", "annual_risk"), "UNKNOWN"),
    }
    return summary, audit_rows


def number(value, digits):
    return f"{Fraction(value):,.{digits}f}".translate(str.maketrans(",.", " ,"))


def usd(micro, digits=4):
    return number(Fraction(micro, MICRO), digits)


def md_row(values):
    return "| " + " | ".join(map(str, values)) + " |"


def section(summary):
    comparisons = summary["comparisons"]
    stops = summary["stops"]
    counts = summary["stop_counts"]
    terminal = summary["terminal_pair"]
    flow_rows, attribution, largest = [], [], []
    for item in comparisons:
        label = f"{item['regime']} / {item['date']}"
        for model, flows in item["flows"].items():
            flow_rows.append(md_row([label, model, *(usd(flows[field]) for field in FLOW_FIELDS)]))
        categories = item["by_category"]
        net = item["B_minus_H"]
        attribution.append(md_row([label, *(
            usd(group[field])
            for group in (categories["common"], categories["B_only"], categories["H_only"])
            for field in ("delta_earned_micro", "delta_open_micro")
        ), *(usd(net[f"delta_{field}"]) for field in FLOW_FIELDS)]))
        largest.append(md_row([label, *[
            f"{row['security_id']} / {row['origin']} / {usd(row['delta_earned_micro'])}"
            for row in item["top_earned"]
        ]]))
    stop_rows = [
        md_row([stop["regime"], stop["model"], stop["date"], len(stop["refused"]), *(
            usd(stop["values"][field], 6)
            for field in ("stock_micro", "cash_micro", "unsettled_micro", "rights_micro", "nav_micro")
        )])
        for stop in stops
    ]
    coincident = [
        (stop, refused) for stop in stops for refused in stop["refused"] if refused["same_issue_earned_micro"] > 0
    ]
    first_overlap, second_overlap = coincident
    sold_with_right = next(
        row for row in comparisons[0]["top_open"]
        if row["H"]["pre_close_shares"] > 0 and row["H"]["post_close_shares"] == 0
    )
    witness = next(stop for stop in stops if stop["regime"] == "0" and stop["model"] == "H")
    late = [
        md_row([row["security_id"], row["origin"], row["planned"], usd(row["amount_micro"])])
        for row in terminal["H"]["positive_open_rights"]
    ]
    shifted = next(
        row for row in summary["positive_conditional_posting_date_differences"]
        if row["regime"] == "2" and row["model"] == "H"
    )
    return "\n".join([
        "## Права, выплаты и денежные остатки при остановке годового пути",
        "",
        "На сохраненных счетах М04 по США проверим, как владение бумагами до операций объясняет различия "
        "начислений и как открытые требования меняют сравнение конечных стоимостей. "
        "Счета стартовали с 100 000 USD 31.12.2019. Сравнение ведется на последней общей дате каждого режима "
        "и отдельно на годовой отсечке двух завершенных путей H и B режима 2",
        "",
        "### Начисления и выплаты на сопоставимых датах",
        "",
        "С нулевым начальным остатком требований $R=E-P$, где $E$ - сумма начислений, "
        "$P$ - сумма условных проводок выплаты по дату оценки включительно. "
        "События сопоставлены по идентификатору выпуска и дате происхождения. "
        "Для общего положительного начисления обе суммы дают одну величину на акцию $d_k$, "
        "поэтому вклад события в $E_B-E_H$ равен $d_k(q_{B,k}-q_{H,k})$, "
        "где $q$ - остаток до операций в день начисления. "
        "При одностороннем владении вклад равен начисленной владельцу сумме со знаком книги. "
        "Из каждого вклада в начисления вычитается разность выплаченных к отсечке сумм, "
        "чтобы получить вклад в остаток прав",
        "",
        "| Режим / закрытие | Книга | Начислено, USD | Выплачено, USD | Открыто прав, USD |",
        "|---|---|---:|---:|---:|",
        *flow_rows,
        "",
        "Разложение B-H в USD по источнику начисления. В каждой паре столбцов показаны "
        "изменение начислений $\\Delta E$ и изменение остатка прав $\\Delta R$. "
        "Разница условных выплат обозначена $\\Delta P$. При базе 100 000 USD один б.п. равен 10 USD",
        "",
        "| Режим / закрытие | Общие, ΔE | Общие, ΔR | Только B, ΔE | Только B, ΔR | Только H, ΔE | Только H, ΔR | Всего ΔE | Всего ΔP | Всего ΔR |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        *attribution,
        "",
        "На годовой дате больший вклад B на общих событиях не компенсирует разницу по одностороннему владению. "
        "Поэтому к отсечке у B меньше и начислений, и условных выплат, и открытых прав",
        "",
        "Три крупнейших вклада по модулю в разницу начислений B-H на каждой границе, в ячейках указаны выпуск, дата происхождения и USD",
        "",
        "| Режим / закрытие | 1 | 2 | 3 |",
        "|---|---|---|---|",
        *largest,
        "",
        "Плановый срок и день отражения выплаты могут различаться даже в условном журнале. "
        f"Например, у H в режиме 2 по {shifted['security_id']} от {shifted['origin']} "
        f"срок {shifted['planned']}, проводка {shifted['posting_date']}, сумма {usd(shifted['amount_micro'])} USD",
        "",
        "### Состав стоимости счета при остановке",
        "",
        "Последняя проверенная оценка включает акции по отметкам закрытия, кассу, чистую выручку к расчету и требования. "
        "В таблице все суммы в USD, включая закрытие с отказом. Более поздние значения остановленных книг UNKNOWN",
        "",
        "| Режим | Книга | Закрытие | Отказы в обязательной продаже | Акции | Касса | Выручка к расчету | Требования | NAV |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
        *stop_rows,
        "",
        f"Во всех {counts['refusals']} отказах количество исполнения и комиссия равны нулю, срок расчета не возник, "
        f"а бумаги остались в оценке. У H в режиме 0 выручка к расчету {usd(witness['values']['unsettled_micro'], 6)} USD "
        f"возникла от исполненной продажи {witness['executed_sales'][0]['security_id']} "
        f"с расчетом {witness['executed_sales'][0]['release']}. Касса на этом закрытии включает "
        f"отдельную условную выплату {usd(witness['cash_bridge']['conditional_payments_micro'])} USD",
        "",
        f"Из {counts['paths']} остановок на {counts['paths_with_positive_earned']} закрытиях были положительные начисления. "
        f"В обоих случаях это право по самому выпуску с отказом, {first_overlap[1]['security_id']}, "
        f"на {first_overlap[0]['date']} в режиме {first_overlap[0]['regime']}. "
        f"У {first_overlap[0]['model']} сумма {usd(first_overlap[1]['same_issue_earned_micro'])} USD, "
        f"у {second_overlap[0]['model']} - {usd(second_overlap[1]['same_issue_earned_micro'])} USD. "
        f"Еще у {counts['paths_with_zero_only_earned']} книги записано только нулевое начисление "
        f"и у {counts['paths_with_no_earned_rows']} книг строк начисления на закрытии нет",
        "",
        f"У H в режиме 0 по {sold_with_right['security_id']} от {sold_with_right['origin']} "
        f"начисление {usd(sold_with_right['H']['earned_micro'])} USD рассчитано "
        f"на {sold_with_right['H']['pre_close_shares']} ранее удерживаемых акций. "
        "На закрытии остаток акций уже нулевой, а требование сохранилось",
        "",
        "### Как учет только выплат изменил бы конечную разницу",
        "",
        "При фиксированных остальных составляющих $V^{paid}=V-R$. "
        "Выплату нельзя еще раз прибавлять к NAV, потому что она переводит сумму из требований в кассу",
        "",
        "| Сравнение 30.12.2020, режим 2 | B, USD | H, USD | B-H, USD | B-H, б.п. от 100 000 USD |",
        "|---|---:|---:|---:|---:|",
        md_row([
            "По начислению", usd(terminal["B"]["nav_micro"], 6), usd(terminal["H"]["nav_micro"], 6),
            usd(terminal["accrual_gap_micro"], 6), number(terminal["accrual_gap_bp"], 7),
        ]),
        md_row([
            "Только условные выплаты", usd(terminal["B"]["payment_only_nav_micro"], 6),
            usd(terminal["H"]["payment_only_nav_micro"], 6),
            usd(terminal["payment_only_gap_micro"], 6), number(terminal["payment_only_gap_bp"], 7),
        ]),
        "",
        f"Учет только выплат увеличивает преимущество B перед H на {usd(terminal['payment_only_minus_accrual_micro'], 3)} USD "
        f"или {number(terminal['payment_only_minus_accrual_bp'], 4)} б.п. "
        "Порядок B и H сохраняется. Весь эффект дают открытые положительные права H. "
        "У B конечная сумма требований равна нулю",
        "",
        "| Выпуск | Дата возникновения права H | Плановый срок | Открытая сумма, USD |",
        "|---|---|---|---:|",
        *late,
        "",
        f"Во всех {summary['actual_evidence_checked_closes']:,} проверенных переходах ".replace(",", " ") +
        "фактическая сумма и дата зачисления, свободная касса и расходуемость отмечены UNKNOWN. "
        "Для проверки расходуемости нужны данные об исполнении, время проводки на конкретном счете "
        f"и свободный остаток до следующей заявки. Конечное сравнение описывает режим 2 с массой {terminal['regime_weight']}. "
        "Из остановленных префиксов годовые исходы и годовой риск не восстанавливаются",
        "",
    ])


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def write_events(path, pairs):
    side_fields = ("recorded", "pre_close_shares", "post_close_shares", "conditional_posting_date", *FLOW_FIELDS)
    event_fields = ("security_id", "origin", "planned", "category", "micro_per_share")
    delta_fields = tuple(f"delta_{field}" for field in FLOW_FIELDS)
    bp_fields = tuple(f"{field.removesuffix('_micro')}_bp" for field in delta_fields)
    header = [
        "scope", "regime", "date", *event_fields,
        *(f"{model}_{field}" for model in ("B", "H") for field in side_fields), *delta_fields, *bp_fields,
    ]
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(header)
        for snapshot, event in pairs:
            writer.writerow([
                snapshot["scope"], snapshot["regime"], snapshot["date"], *(event[key] for key in event_fields),
                *(event[model][field] for model in ("B", "H") for field in side_fields),
                *(event[key] for key in (*delta_fields, *bp_fields)),
            ])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    books, exits, versions = read_study(args.root)
    summary, audit_rows = summarize(books, exits)
    args.output.mkdir(parents=True, exist_ok=False)
    write_json(args.output / "input_versions.json", versions)
    write_json(args.output / "summary.json", summary)
    write_events(args.output / "event_attribution.csv", audit_rows)
    (args.output / "section.md").write_text(section(summary), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
