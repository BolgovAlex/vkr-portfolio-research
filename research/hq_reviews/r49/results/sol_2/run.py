"""Пять искусственных закрытий R49 с возобновляемым денежным учетом."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path


SCOPE = "SYNTHETIC_ONLY"
MODELS = ("H", "B", "M")
CASES = ("MARK", "TOUCH", "NONE", "BUY_ONLY", "SELL_ONLY")
CALENDARS = ("REGULAR", "GAP")
DAYS = range(5)
MICRO_PER_CENT = 10_000
HERE = Path(__file__).resolve().parent
INPUTS = "research/hq_reviews/r49/inputs"
CONTEXT = ("case", "model", "calendar", "t", "scope")
CLOSING_FIELDS = (
    "opening", "released", "cash", "pending", "rights", "equity", "nav", "release_day",
    "reserve_required", "reserve_released",
)
LEDGER_FIELDS = (
    *CONTEXT, *CLOSING_FIELDS, "holding_revaluation", "trade_cost", "grant", "pay", "nav_change",
    "pending_prior_after_release", "proceeds_today", "buying_power_overstatement",
)
INITIAL_FIELDS = ("case", "model", "calendar", "scope", "cash", "reserve", "pending", "rights", "equity", "nav")
CALENDAR_FIELDS = (
    "case", "model", "t", "scope", "opening_regular", "opening_gap", "regular_minus_gap",
    "exclusive_lower", "inclusive_upper", "only_calendar",
)
OBLIGATION_FIELDS = (
    "case", "model", "scope", "lower", "lower_included", "upper", "upper_included",
    "first_regular", "first_gap",
)
SUMMARY_FIELDS = (
    "case", "model", "scope", "first_different_t", "different_openings", "maximum_opening_gap",
    "maximum_overstatement_regular", "maximum_overstatement_regular_t",
    "maximum_overstatement_gap", "maximum_overstatement_gap_t",
)


def _require(mapping, key, label):
    if not isinstance(mapping, dict) or key not in mapping:
        raise ValueError(f"missing {label}.{key}")
    return mapping[key]


def _integer(value, label, *, signed=False):
    if type(value) is not int or (not signed and value < 0):
        raise ValueError(f"invalid integer: {label}")
    return value


def _money(mapping, key, label):
    return _integer(_require(mapping, key, label), f"{label}.{key}")


def _json_text(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _digest(raw):
    return sha256(raw).hexdigest()


def _calendar(days):
    if (
        not isinstance(days, list) or any(type(day) is not int or day not in DAYS for day in days)
        or len(set(days)) != len(days)
    ):
        raise ValueError("invalid settlement_days")
    return sorted(days)


def _release_day(calendar):
    after = [day for day in calendar if day > 0]
    if len(after) < 2:
        raise ValueError("settlement_days lacks two sessions after D0 for the pending sale")
    return after[1] + 1


def _initial_rights(book):
    rights = _require(book, "rights", "book")
    if not isinstance(rights, list):
        raise ValueError("invalid book.rights")
    seen = set()
    total = 0
    for row in rights:
        key = _require(row, "sid", "book.rights"), _require(row, "origin", "book.rights")
        if not all(isinstance(part, str) and part for part in key) or key in seen:
            raise ValueError(f"invalid or repeated book.rights key: {key}")
        seen.add(key)
        total += _money(row, "amount", f"book.rights {key}")
    return total


def _deal(book, deal, t):
    debit, proceeds, fees = (_money(deal, key, "deal") for key in ("debit", "proceeds", "fees"))
    fills = _require(deal, "fills", "deal")
    if not isinstance(fills, dict):
        raise ValueError("invalid deal.fills")
    if t:
        if fills or debit or proceeds or fees:
            raise ValueError(f"deal after D0: D{t}")
        return debit, proceeds

    positions = _require(book, "positions", "book")
    if not isinstance(positions, dict):
        raise ValueError("invalid book.positions")
    changes = {
        sid: _integer(_require(row, "change", f"book.positions.{sid}"), f"book.positions.{sid}.change", signed=True)
        for sid, row in positions.items()
    }
    expected_keys = {sid for sid, change in changes.items() if change}
    if fills.keys() != expected_keys:
        raise ValueError(f"deal.fills keys differ: {sorted(fills.keys() ^ expected_keys)}")
    for sid, filled in fills.items():
        _integer(filled, f"deal.fills.{sid}", signed=True)
        if filled not in (0, changes[sid]) or filled < -_money(positions[sid], "held", f"book.positions.{sid}"):
            raise ValueError(f"deal.fills inconsistent with the D0 position: {sid}")
    buy = any(q > 0 for q in fills.values())
    sell = any(q < 0 for q in fills.values())
    if (buy, sell, buy or sell) != (bool(debit), bool(proceeds), bool(fees)):
        raise ValueError("deal debit, proceeds or fees differ from filled sides")
    return debit, proceeds


def _previous(state, t, calendar, book_sha256):
    if state is None or _money(state, "t", "state") != t - 1:
        raise ValueError(f"state.t must be D{t - 1} before D{t}")
    if _require(state, "scope", "state") != SCOPE or _require(state, "book_sha256", "state") != book_sha256:
        raise ValueError("state scope or book_sha256 differs")
    if _require(state, "settlement_days", "state") != calendar:
        raise ValueError("state.settlement_days differ")
    cash, pending, rights, equity, nav = (
        _money(state, field, "state") for field in ("cash", "pending", "rights", "equity", "nav")
    )
    release = _require(state, "release_day", "state")
    if nav != cash + pending + rights + equity:
        raise ValueError("state.nav differs from closing assets")
    if pending:
        if type(release) is not int or release != _release_day(calendar) or release < t:
            raise ValueError("state.release_day invalid for pending sales")
    elif release is not None:
        raise ValueError("state.release_day present without pending sales")
    return cash, pending, rights, release


def ledger(book, state, t, settlement_days, deal, equity, grant, pay):
    """Провести один искусственный день, вернув новый JSON-снимок."""
    _integer(t, "t")
    if t not in DAYS:
        raise ValueError(f"t outside D0-D4: {t}")
    calendar = _calendar(settlement_days)
    equity, grant, pay = (_integer(value, key) for value, key in ((equity, "equity"), (grant, "grant"), (pay, "pay")))
    debit, proceeds = _deal(book, deal, t)
    book_sha256 = _digest(_json_text(book).encode("utf-8"))
    reserve = released = 0
    if t == 0:
        if state is not None:
            raise ValueError("state must be None before D0 only")
        cash = _money(book, "cash", "book")
        reserve = _money(book, "reserve", "book")
        if reserve > cash or debit > reserve:
            raise ValueError("D0 reserve cannot be funded from opening cash or cover deal.debit")
        rights = _initial_rights(book)
        pending = proceeds
        release_day = _release_day(calendar) if pending else None
    else:
        cash, pending, rights, release_day = _previous(state, t, calendar, book_sha256)
        if release_day == t:
            released, pending, release_day = pending, 0, None

    opening = cash + released
    rights_after = rights + grant - pay
    if rights_after < 0:
        raise ValueError(f"pay exceeds outstanding rights on D{t}")
    cash_after = opening - debit + pay
    return dict(
        scope=SCOPE, t=t, opening=opening, released=released,
        cash=cash_after, pending=pending, rights=rights_after, equity=equity,
        nav=cash_after + pending + rights_after + equity, release_day=release_day,
        reserve_required=reserve, reserve_released=reserve - debit,
        settlement_days=calendar, book_sha256=book_sha256,
    )


def _load(root):
    pins = json.loads((HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
    raw = {}
    for path, digest in pins.items():
        data = (root / path).read_bytes()
        if _digest(data) != digest:
            raise ValueError(f"input_hash: {path}")
        raw[path] = data
    checks = {
        name: h for h, name in (line.split() for line in raw[f"{INPUTS}/handoff.sha256"].decode().splitlines())
    }
    if any(pins[name] != h for name, h in checks.items()):
        raise ValueError("R49 handoff differs")
    return tuple(json.loads(raw[f"{INPUTS}/{name}.json"]) for name in ("seed", "tape", "examples"))


def _holdings_value(holdings, marks):
    result = 0
    for sid, shares in holdings.items():
        _integer(shares, f"holdings.{sid}")
        if shares:
            cents = _money(marks, sid, "marks")
            if cents <= 0:
                raise ValueError(f"nonpositive marks.{sid}")
            result += shares * cents * MICRO_PER_CENT
    return result


def _initial(book):
    holdings = {sid: row["held"] for sid, row in book["positions"].items()}
    marks = {sid: row["mark_cents"] for sid, row in book["positions"].items()}
    equity = _holdings_value(holdings, marks)
    rights = _initial_rights(book)
    return dict(cash=book["cash"], reserve=book["reserve"], pending=0, rights=rights,
                equity=equity, nav=book["cash"] + rights + equity)


def _day_rows(case, model, calendar, book, settlement_days, tape, fixture):
    before = {sid: row["held"] for sid, row in book["positions"].items()}
    after = fixture["after"]
    if after.keys() != before.keys() or any(
        before[sid] + fixture["fills"].get(sid, 0) != n for sid, n in after.items()
    ):
        raise ValueError(f"example.after differs from filled quantities: {case} {model}")
    previous_marks = {sid: row["mark_cents"] for sid, row in book["positions"].items()}
    prior_nav = _initial(book)["nav"]
    result, checkpoints = [], []
    state = None
    for t, day in enumerate(tape):
        if (day["case"], day["t"], day["scope"], fixture["scope"]) != (case, t, SCOPE, SCOPE):
            raise ValueError(f"tape or example scope differs: {case} {model} D{t}")
        deal = {key: fixture[key] for key in ("fills", "debit", "proceeds", "fees")} if t == 0 else {
            "fills": {}, "debit": 0, "proceeds": 0, "fees": 0,
        }
        marks = day["marks"]
        grant, pay = fixture["grant"][t], fixture["pay"][t]
        opening_holdings = before if t == 0 else after
        equity = _holdings_value(after, marks)
        state = ledger(book, state, t, settlement_days, deal, equity, grant, pay)
        revaluation = _holdings_value(opening_holdings, marks) - _holdings_value(opening_holdings, previous_marks)
        traded_value = sum(q * marks[sid] * MICRO_PER_CENT for sid, q in deal["fills"].items())
        trade_cost = deal["debit"] - deal["proceeds"] - traded_value
        nav_change = state["nav"] - prior_nav
        if trade_cost != deal["fees"] or nav_change != revaluation - trade_cost + grant:
            raise ValueError(f"NAV bridge differs: {case} {model} {calendar} D{t}")

        # В правах после платежа нет суммы pay, поэтому она добавляется один раз
        bias = state["pending"] + state["rights"] + pay
        result.append(dict(
            case=case, model=model, calendar=calendar, t=t, scope=SCOPE,
            **{field: state[field] for field in CLOSING_FIELDS},
            holding_revaluation=revaluation, trade_cost=trade_cost, grant=grant, pay=pay,
            nav_change=nav_change, pending_prior_after_release=state["pending"] - deal["proceeds"],
            proceeds_today=deal["proceeds"], buying_power_overstatement=bias,
        ))
        prior_nav, previous_marks = state["nav"], marks
        state = json.loads(_json_text(state))
        if t in (1, 2):
            checkpoints.append(dict(case=case, model=model, calendar=calendar, t=t, scope=SCOPE, state=state))
    return result, checkpoints


def _first_days(openings, amount):
    return tuple(
        next((t for t, available in enumerate(openings[name], 1) if amount <= available), "OUTSIDE_WINDOW")
        for name in CALENDARS
    )


def obligation_intervals(openings):
    """Интервалы неотрицательной суммы по первым возможным открытиям D1-D4."""
    thresholds = sorted({value for name in CALENDARS for value in openings[name]})
    if not thresholds or thresholds[0] < 0 or any(len(openings[name]) != 4 for name in CALENDARS):
        raise ValueError("opening obligations require nonnegative D1-D4 resources")
    result = []
    lower = 0
    for upper in (*thresholds, None):
        first_regular, first_gap = _first_days(openings, upper if upper is not None else thresholds[-1] + 1)
        if result and (first_regular, first_gap) == (result[-1]["first_regular"], result[-1]["first_gap"]):
            result[-1].update(upper=upper if upper is not None else "UNBOUNDED", upper_included="YES" if upper is not None else "NO")
        else:
            result.append(dict(
                lower=lower, lower_included="NO" if result else "YES",
                upper=upper if upper is not None else "UNBOUNDED", upper_included="YES" if upper is not None else "NO",
                first_regular=first_regular, first_gap=first_gap,
            ))
        lower = upper
    return result


def _calendars(case, model, chains):
    regular, gap = (chains[calendar] for calendar in CALENDARS)
    openings = {name: [row["opening"] for row in chains[name][1:]] for name in CALENDARS}
    rows, differences = [], []
    for reg, delayed in zip(regular, gap):
        t = reg["t"]
        if reg["nav"] != delayed["nav"]:
            raise ValueError(f"settlement calendar changed NAV: {case} {model} D{t}")
        if t == 0:
            continue
        a, b = reg["opening"], delayed["opening"]
        only = "REGULAR" if a > b else "GAP" if b > a else "NONE"
        if a != b:
            differences.append((t, abs(a - b)))
        rows.append(dict(
            case=case, model=model, t=t, scope=SCOPE,
            opening_regular=a, opening_gap=b, regular_minus_gap=a - b,
            exclusive_lower=min(a, b) if a != b else "NONE",
            inclusive_upper=max(a, b) if a != b else "NONE", only_calendar=only,
        ))

    peak_error = {
        calendar: max(rows, key=lambda row: row["buying_power_overstatement"])
        for calendar, rows in chains.items()
    }
    summary = dict(
        case=case, model=model, scope=SCOPE, first_different_t=differences[0][0] if differences else "NONE",
        different_openings=len(differences), maximum_opening_gap=max((gap for _, gap in differences), default=0),
        maximum_overstatement_regular=peak_error["REGULAR"]["buying_power_overstatement"],
        maximum_overstatement_regular_t=peak_error["REGULAR"]["t"],
        maximum_overstatement_gap=peak_error["GAP"]["buying_power_overstatement"],
        maximum_overstatement_gap_t=peak_error["GAP"]["t"],
    )
    obligations = [dict(case=case, model=model, scope=SCOPE, **interval) for interval in obligation_intervals(openings)]
    return rows, obligations, summary


def _strict(seed):
    books = {}
    for model in MODELS:
        fe = [row for row in seed["books"][model]["rights"] if row["sid"] == "CUSIP.337932107"]
        if len(fe) != 1 or fe[0]["due"] != 0:
            raise ValueError(f"missing fixed FE precondition: {model}")
        books[model] = dict(
            status="STOP", reason="FE_NONSESSION", submission="STOP", reads=0,
            amount=fe[0]["amount"], actual_credit="UNKNOWN", actual_available="UNKNOWN",
        )
    return dict(scope=SCOPE, mode="STRICT", by_model=books, event_coverage="UNKNOWN", annual_slots="NOT_GRANTED")


def run(root, output):
    seed, tape, examples = _load(root)
    if (
        seed["scope"] != SCOPE or seed["submission"] != "STOP" or set(seed["books"]) != set(MODELS)
        or set(seed["settlement_days"]) != set(CALENDARS) or set(tape) != set(CASES) or set(examples) != set(CASES)
    ):
        raise ValueError("R49 scope or scenario coverage differs")
    strict = _strict(seed)
    ledger_rows, initial, checkpoints, calendars, obligations, summaries = [], [], [], [], [], []
    for case in CASES:
        if len(tape[case]) != len(DAYS) or set(examples[case]) != set(MODELS):
            raise ValueError(f"session or book coverage differs: {case}")
        for model in MODELS:
            book = seed["books"][model]
            fixture = examples[case][model]
            chains = {}
            for calendar in CALENDARS:
                initial.append(dict(case=case, model=model, calendar=calendar, scope=SCOPE, **_initial(book)))
                rows, saved = _day_rows(case, model, calendar, book, seed["settlement_days"][calendar], tape[case], fixture)
                ledger_rows.extend(rows)
                checkpoints.extend(saved)
                chains[calendar] = rows
            gaps, first, summary = _calendars(case, model, chains)
            calendars.extend(gaps)
            obligations.extend(first)
            summaries.append(summary)

    output.mkdir(parents=True, exist_ok=False)
    digests = []
    for name, fields, rows in (
        ("initial.csv", INITIAL_FIELDS, initial),
        ("ledger.csv", LEDGER_FIELDS, ledger_rows),
        ("calendars.csv", CALENDAR_FIELDS, calendars),
        ("obligations.csv", OBLIGATION_FIELDS, obligations),
        ("summary.csv", SUMMARY_FIELDS, summaries),
    ):
        path = output / name
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        digests.append(f"{_digest(path.read_bytes())}  {name}\n")
    for name, obj in (("checkpoints.json", checkpoints), ("strict.json", strict)):
        path = output / name
        path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        digests.append(f"{_digest(path.read_bytes())}  {name}\n")
    (output / "output.sha256").write_text("".join(digests), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
