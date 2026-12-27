"""Сверка с опубликованными строками без пересчета пути по счетам"""

import json

from adapter import MODELS, require, right_key
from annual import R58

FEB_END = "2020-02-28"
MARCH_END = "2020-03-31"
FE_KEY = "CUSIP.337932107", "2020-02-06"
FEB_RIGHTS = "research/hq_reviews/r57/inputs/rights.csv"


def check_archive(root, common, register, daily, days):
    known = {(r["security_id"], r["date"]): r for r in register if r["terms_status"] == "OK"}
    feb, opening = {}, {}
    for row in common.read(root / FEB_RIGHTS):
        pair = row["security_id"], row["ex"]
        model = row["model"]
        key = model, *pair
        require(key not in feb and pair in known and pair[1] <= FEB_END, "/".join(key), "FEB_RIGHT_KEY")
        terms = known[pair]
        grant = int(row["grant_micro"])
        paid = int(row["paid_by_end_micro"])
        amount_open = int(row["open_at_end_micro"])
        pay = terms["first_model_close"]
        earlier = bool(pay and pay <= FEB_END)
        require(int(row["quantity_before"]) * terms["per_share_micro"] == grant and grant == paid + amount_open
                and paid == (grant if earlier else 0) and row["paid_conditional_date"] == (pay if earlier else ""),
                "/".join(key), "FEB_RIGHT_AMOUNT_OR_DATE")
        require(row["actual_credit"] == row["actual_spendability"] == "UNKNOWN", "/".join(key), "FEB_ACTUAL_STATUS")
        feb[key] = grant
        if not earlier:
            opening[key] = amount_open
    expected_feb = {(m, *pair) for pair in known if pair[1] <= FEB_END for m in MODELS}
    require(feb.keys() == expected_feb, "feb", "FEB_RIGHTS_COVERAGE")

    records = common.read(root / R58 / "record/events.csv")
    positions = common.index(common.read(root / R58 / "record/positions.csv"), "model", "date", "security_id")
    staffed = {(model, day) for model, day, _ in positions}
    earned, paid, blocked = {}, {}, set()
    for row in records:
        model, origin, day = (row[k] for k in ("model", "origin", "date"))
        sid, action = row["security_id"], row["action"]
        pair = sid, origin
        key = model, *pair
        label = "/".join(key)
        require(model in MODELS and FEB_END < day <= MARCH_END and day in days, label, "MARCH_RECORD_SCOPE")
        if action in ("EARN", "NO_HOLDING_UNKNOWN_TERMS"):
            prior = days[days.index(day) - 1]
            require(day == origin and (model, prior) in staffed, label, "MARCH_ORIGIN_OR_PRIOR_POSITION_GAP")
            qty = int(positions.get((model, prior, sid), {"shares": "0"})["shares"])
            if action == "NO_HOLDING_UNKNOWN_TERMS":
                require(key not in blocked and pair not in known and qty == 0
                        and row["planned"] == row["amount_micro"] == "UNKNOWN", label, "MARCH_IGNORED_TERMS")
                blocked.add(key)
                continue
            require(key not in earned and pair in known, label, "MARCH_EARN_KEY")
            require(row["planned"] == known[pair]["planned_date"]
                    and int(row["amount_micro"]) == qty * known[pair]["per_share_micro"], label, "MARCH_EARN_TERMS")
            earned[key] = int(row["amount_micro"])
        else:
            require(action == "PAY_AFTER_TRADE" and key not in paid and pair in known,
                    label, "MARCH_PAYMENT_KEY_OR_ACTION")
            require(day == known[pair]["first_model_close"] and row["planned"] == known[pair]["planned_date"],
                    label, "MARCH_PAYMENT_TERMS")
            paid[key] = int(row["amount_micro"])
    expected_earned = {(m, *pair) for pair in known if FEB_END < pair[1] <= MARCH_END for m in MODELS}
    expected_blocked = {(m, row["security_id"], row["date"]) for row in register for m in MODELS
                        if row["terms_status"] != "OK" and FEB_END < row["date"] <= MARCH_END}
    require(earned.keys() == expected_earned and blocked == expected_blocked, "march", "MARCH_EVENT_COVERAGE")
    all_march_rights = opening | earned
    expected_paid = {key: value for key, value in all_march_rights.items()
                     if (pay := known[key[1:]]["first_model_close"]) and pay <= MARCH_END}
    require(paid == expected_paid, "march", "MARCH_PAYMENT_TOTALS_OR_KEYS")

    hashes = {row["date"]: row for row in daily if FEB_END < row["date"] <= MARCH_END}
    saved_hashes = common.index(common.read(root / R58 / "record/coverage.csv"), "date")
    require({d for (d,) in saved_hashes} == hashes.keys(), "coverage", "MARCH_COVERAGE_DATES")
    for (day,), archived in saved_hashes.items():
        row = hashes[day]
        require((int(archived["keys"]), int(archived["registered"]), archived["coverage_sha256"]) ==
                (row["coverage_keys"], row["registered_events"], row["coverage_sha256"]), day, "MARCH_COVERAGE_HASH")

    by_model = {}
    for model in MODELS:
        account = json.loads((root / R58 / f"inputs/annual/{model}.json").read_text(encoding="utf-8"))
        require((account["date"], account["model"]) == (MARCH_END, model), model, "MARCH_ACCOUNT_IDENTITY")
        rights = {right_key(row): (row["planned"], row["amount_micro"]) for row in account["rights"]}
        expect_open = {key[1:]: (known[key[1:]]["planned_date"], value) for key, value in all_march_rights.items()
                       if key[0] == model and key not in paid}
        require(rights == expect_open and len(rights) == len(account["rights"]), model, "MARCH_END_RIGHTS_MISMATCH")
        by_model[model] = dict(
            feb_open_count=sum(key[0] == model for key in opening),
            feb_open_micro=sum(value for key, value in opening.items() if key[0] == model),
            march_earned_count=sum(key[0] == model for key in earned),
            march_earned_micro=sum(value for key, value in earned.items() if key[0] == model),
            march_paid_count=sum(key[0] == model for key in paid),
            march_paid_micro=sum(value for key, value in paid.items() if key[0] == model),
            fe_paid_micro=paid[model, *FE_KEY],
            march_end_open_count=len(rights), march_end_open_micro=sum(value for _, value in rights.values()),
        )
    return dict(control="PUBLISHED_ARCHIVE_JOIN", feb_right_rows=len(feb), march_register_hashes=len(saved_hashes),
                march_record_rows=len(records), fe_model_close=known[FE_KEY]["first_model_close"],
                books=by_model, actual_spendability="UNKNOWN", strict="STOP")
