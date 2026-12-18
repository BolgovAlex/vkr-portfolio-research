"""Пересчет допуска М05 по публичным сводкам и денежным квитанциям"""

import csv
import gzip
import io
import json
import sys
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


CAPS = Path("research/algorithm_growth/annual_joint_caps")
T2 = Path("research/algorithm_growth/m05_t2_r12/evidence")
T1 = Path("research/algorithm_growth/m05_t1_r10/evidence")
HQ = Path("research/hq_reviews")
T2_INPUT_SHA256 = "8cccfd111786d571717b16c501540a7fd02551531afb0b872b599c7c0f716fdf"
T2_ADAPTER = "ea2dfac08978552fa13d110268f1ad88142497f9"
A, B, C = "2017-03-31", "2018-04-30", "2020-12-31"
METHODS = ("kelly", "markowitz")
WEIGHTS = (Fraction(1, 9), Fraction(4, 9), Fraction(4, 9))
EQUITY_HAIRCUT = Fraction(1, 5)
WORST_PRICE_ERROR = Fraction(1, 100)
RETAINED_EQUITY = (1 - EQUITY_HAIRCUT) * (1 - WORST_PRICE_ERROR)


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def pinned(path, expected):
    content = path.read_bytes()
    require(sha256(content).hexdigest() == expected, f"SHA-256 {path}")
    return content


def read_table(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"), newline="")))


def bind_keys(rows, expected, source):
    keys = [row["key"] for row in rows]
    unique = set(keys)
    if len(keys) != len(unique) or unique != set(expected):
        absent = sorted(set(expected) - unique)
        other = sorted(unique - set(expected))
        raise ValueError(f"{source}: полный ключ, пропуски {absent}, лишние {other}, повторы {len(keys) - len(unique)}")


def archive_books(plan, raw, versions):
    transferred = json.loads(gzip.decompress(raw["transfer/paths.json.gz"]))
    require(set(transferred) == {A, B}, "Календари переноса")
    transfers = json.loads(raw["transfer/protocol.json"])["calendars"]
    calendars = {**transferred, C: json.loads(gzip.decompress(raw["paths.json.gz"]))}
    expected_masks = {"base", "pair_12", "pair_13", "pair_24", "pair_34"}
    require(
        plan["regimes"] == [0, 1, 2] and set(plan["methods"]) == set(METHODS)
        and set(plan["access"]) == expected_masks and 20 in plan["ceiling_percent"]
        and plan["families"] == {"series": ["pair_12", "pair_34"], "separated": ["pair_13", "pair_24"]},
        "Опора полного закона М05",
    )
    index = {}
    for day, scenarios in calendars.items():
        protocol = raw["protocol.json"]
        if day != C:
            protocol = b"\0".join((protocol, raw["transfer/protocol.json"], day.encode("ascii")))
        route = versions[day]
        terminal = plan["terminal"] if day == C else transfers[day]["terminal"]
        decisions = 12 if day == C else transfers[day]["scheduled_decisions"]
        require([mode["mode"] for mode in scenarios] == [0, 1, 2], f"Режимы {day}")
        for scenario, weight in zip(scenarios, WEIGHTS):
            require(
                Fraction(scenario["market"]["weight"]) == weight
                and len(scenario["scheduled_exec"]) == route["decisions"] == decisions
                and scenario["protocol_sha256"] == route["protocol_sha256"] == sha256(protocol).hexdigest()
                and scenario["source_sha256"]["nominal_year"] == route["source_sha256"]
                and route["terminal"] == terminal,
                f"Привязка архива {day}/{scenario['mode']}",
            )
            for method in METHODS:
                cases = scenario["results"][f"conservative/{method}/20"]
                require(set(cases) == expected_masks, f"Набор масок {day}/{scenario['mode']}/{method}")
                for mask, archived in cases.items():
                    key = f"{day}/{scenario['mode']}/{method}/{mask}"
                    require(
                        archived["complete"] is True and archived["stop"] is None
                        and archived["last_mark"] == terminal and archived["marks"] == 253
                        and archived["signals"] == decisions and Fraction(archived["maximum_target_share"]) <= Fraction(1, 5),
                        f"Архивная книга {key}",
                    )
                    index[key] = (archived, weight, route["protocol_sha256"])
    require(len(index) == 90, "Поддержка 90 книг")
    return index


def check_money(row, reviewed, archived, initial, limit, commission):
    key = row["key"]
    accrued = Fraction(reviewed["rights_accrued_usd"])
    paid = Fraction(reviewed["rights_paid_usd"])
    rights = accrued - paid
    amounts = {
        "settled_cash_usd": Fraction(reviewed["settled_cash_usd"]),
        "unsettled_sales_usd": Fraction(reviewed["unsettled_sales_usd"]),
        "equity_usd": Fraction(archived["retained_equity_usd"]),
        "R_usd": rights,
    }
    require(0 <= paid <= accrued and rights == Fraction(reviewed["dividend_receivables_usd"]),
            f"{key}: движение R")
    require(min(amounts.values()) >= 0 and amounts["equity_usd"] == Fraction(reviewed["marked_positions_usd"]),
            f"{key}: компоненты независимой квитанции")
    for name, value in amounts.items():
        require(value == Fraction(row[name]), f"{key}: компонент {name}")
    nav = sum(amounts.values())
    equity, cash, pending = (amounts[name] for name in ("equity_usd", "settled_cash_usd", "unsettled_sales_usd"))
    require(
        nav == Fraction(archived["nav_usd"]) == initial - Fraction(archived["loss_usd"])
        == Fraction(reviewed["nav_usd"]) == Fraction(row["nav_usd"]) == Fraction(row["archive_nav_usd"])
        and equity == Fraction(row["archive_equity_usd"]),
        f"{key}: NAV",
    )
    fees = Fraction(reviewed["fees_usd"])
    turnover = Fraction(reviewed["turnover_usd"])
    require(
        fees == commission * turnover == Fraction(archived["fees_usd"]) == Fraction(row["fees_usd"])
        and turnover == Fraction(row["turnover_from_fees_usd"]),
        f"{key}: оборот и комиссия",
    )
    paid_count = int(row["paid_claims"])
    opened_count = int(row["open_claims"])
    require(paid_count == reviewed["paid_claims"] and opened_count == reviewed["open_claims"]
            and (rights == 0) == (opened_count == 0), f"{key}: счетчики прав")
    no_writeoff = initial - nav + (1 - RETAINED_EQUITY) * equity
    full_writeoff = initial - cash - pending - RETAINED_EQUITY * equity
    status = "PASS" if full_writeoff <= limit else "FAIL"
    require(
        full_writeoff - no_writeoff == rights
        and full_writeoff == Fraction(row["loss_after_writeoff_usd"]) == Fraction(reviewed["loss_after_writeoff_usd"])
        and limit - no_writeoff == Fraction(row["slack_before_writeoff_usd"]) == Fraction(reviewed["slack_usd"])
        and status == row["status"] == reviewed["status"],
        f"{key}: списание и статус",
    )
    return {
        **{name: str(value) for name, value in amounts.items()},
        "nav_usd": str(nav),
        "rights_accrued_usd": str(accrued),
        "rights_paid_usd": str(paid),
        "paid_claims": paid_count,
        "open_claims": opened_count,
        "fees_usd": str(fees),
        "turnover_usd": str(turnover),
        "loss_without_writeoff_usd": str(no_writeoff),
        "loss_after_writeoff_usd": str(full_writeoff),
        "slack_usd": str(limit - full_writeoff),
        "status": status,
    }


def check_t1(key, result, earlier, row, reviewed, old_adapter):
    require(
        row["batch"] == "T1" and row["queue_order"] == "" and row["adapter_commit"] == old_adapter
        and row["trace_sha256"] == result["trace_sha256"] == earlier["trace_sha256"]
        and row["witness_sha256"] == result["witness_sha256"] == earlier["witness_sha256"]
        and result["passes_terminal_stress"] and earlier["passes"],
        f"{key}: привязка T1",
    )
    for source, target in (
        ("cash", "settled_cash_usd"), ("unsettled_sales", "unsettled_sales_usd"),
        ("rights", "dividend_receivables_usd"), ("equity", "marked_positions_usd"),
        ("rights_accrued", "rights_accrued_usd"), ("rights_paid", "rights_paid_usd"),
    ):
        require(Fraction(earlier[source]) == Fraction(reviewed[target]), f"{key}: T1 {source}")


def verify_rows(rows, books, index, plans, t1, old_review, old_adapter, queue, phase, limit, initial, commission):
    bind_keys(rows, index, "T2")
    require(books.keys() == index.keys(), "Полные ключи независимой квитанции")
    new = {r["key"]: (i, r) for i, r in enumerate(queue, 1)}
    require(len(new) == len(queue) == 87 and t1.keys().isdisjoint(new) and len(t1) == 3,
            "Разбиение на T1 и T2")
    require([r["key"] for r in rows] == [*t1, *new], "Порядок T1 и T2")
    require([r["batch"] for r in queue] == list("PP" + "B" * 26 + "A" * 30 + "C" * 29)
            and list(new)[:2] == [B + "/0/kelly/base", C + "/0/kelly/pair_24"], "Очередь P → B → A → C")
    require(phase.keys() == set(t1) | set(list(new)[:2])
            and all(books[key] == reviewed for key, reviewed in phase.items()), "Ранняя квитанция P")
    trace_counts = Counter(book["trace_sha256"] for book, _, _ in index.values())
    require(Counter(trace_counts.values()) == {1: 82, 2: 1, 3: 2}, "85 связок исходных трасс")
    require(len({row["witness_sha256"] for row in rows}) == 90, "90 хешей выписок по ключу")
    fingerprints = {}
    output = []
    for row in rows:
        key = row["key"]
        reviewed = books[key]
        archived, weight, route = index[key]
        day, regime, method, mask = key.split("/")
        code = archived["trace_sha256"]
        require(
            (day, regime, method, mask) == tuple(row[k] for k in ("calendar_origin", "regime", "method", "mask"))
            and Fraction(row["regime_weight"]) == weight
            and code == row["trace_sha256"] == row["trace_seen_sha256"] == reviewed["trace_sha256"]
            and len(bytes.fromhex(row["witness_sha256"])) == 32
            and reviewed["marks"] == 253 and reviewed["transitions"] == 252
            and reviewed["decisions"] == archived["signals"]
            and reviewed["orders"] == archived["orders"] and reviewed["fills"] == archived["fills"],
            f"{key}: архив, квитанция и полный ключ",
        )
        calls = int(key in new)
        require(int(row["engine_calls"]) == int(row["attempt_count"]) == calls, f"{key}: счетчики")
        if calls:
            n, queued = new[key]
            require(
                n == int(row["queue_order"]) and queued["batch"] == row["batch"]
                and queued["trace_sha256"] == code and int(queued["same_digest_rows"]) == trace_counts[code]
                and row["witness_sha256"] == reviewed["witness_sha256"] and row["adapter_commit"] == T2_ADAPTER
                and row["protocol_sha256"] == route and int(row["orders"]) == archived["orders"]
                and int(row["fills"]) == archived["fills"]
                and Fraction(queued["slack_usd_at_1pct"]) == Fraction(row["slack_before_writeoff_usd"]),
                f"{key}: привязка T2",
            )
        else:
            accepted = t1[key]
            check_t1(key, accepted, old_review[accepted["book"]], row, reviewed, old_adapter)
        amounts = check_money(row, reviewed, archived, initial, limit, commission)
        require(fingerprints.setdefault(code, amounts) == amounts, f"{key}: данные общего SHA")
        masses = {}
        for family, members in plans.items():
            intercept = weight if mask == "base" else Fraction(0)
            slope = -weight if mask == "base" else weight / 2 if mask in members else Fraction(0)
            masses[family] = {"intercept": str(intercept), "q_coefficient": str(slope)}
        output.append({
            "key": key, "calendar_origin": day, "regime": regime, "method": method, "mask": mask,
            "regime_weight": str(weight), "trace_sha256": code, "witness_sha256": row["witness_sha256"],
            "batch": row["batch"], "orders": int(archived["orders"]), "fills": int(archived["fills"]),
            "law_mass": masses, **amounts,
        })
    return output


def law_probabilities(rows, families, limit):
    laws = []
    for day in (A, B, C):
        for method in METHODS:
            cohort = [r for r in rows if r["calendar_origin"] == day and r["method"] == method]
            require(len(cohort) == 15, f"Массы {day}/{method}")
            for family in families:
                masses = [r["law_mass"][family] for r in cohort]
                over = [
                    mass for row, mass in zip(cohort, masses)
                    if Fraction(row["loss_after_writeoff_usd"]) > limit
                ]
                intercept, slope = (
                    sum(Fraction(mass[field]) for mass in over)
                    for field in ("intercept", "q_coefficient")
                )
                require(
                    sum(Fraction(mass["intercept"]) for mass in masses) == 1
                    and sum(Fraction(mass["q_coefficient"]) for mass in masses) == 0,
                    f"Нормировка {day}/{method}/{family}",
                )
                laws.append({
                    "calendar_origin": day, "method": method, "family": family,
                    "lower_intercept": str(intercept), "lower_q_coefficient": str(slope),
                    "upper_intercept": str(intercept), "upper_q_coefficient": str(slope),
                })
    return laws


def audit_terra(app, b_keys, rows, terra_sha):
    subset = {r["key"]: r for r in rows if r["calendar_origin"] == B}
    claims = app["books"]
    bind_keys(b_keys, subset, "Ключи R11b")
    bind_keys(claims, subset, "Сводка R11b")
    expected_pins = {r["key"]: (r["trace_sha256"], r["source"]) for r in b_keys}
    require(
        len(subset) == 30 and app["source_unknown_rows"] == 0 and app["new_ledger_calls"] == 0
        and app["linked_t2_books"] == 27 and app["offline_t1_books_verified"] == 3
        and app["terra_sha256"] == terra_sha,
        "Привязка приложения B",
    )
    no_entitlement, nvt, bridge_pending = 0, 0, 0
    for row in claims:
        key = row["key"]
        rec = subset[key]
        require(
            (row["trace_sha256"], row["source"]) == expected_pins[key]
            and row["trace_sha256"] == rec["trace_sha256"] and row["linked_book"]
            and row["ordinary_nvt_status"] == "NO_ENTITLEMENT"
            and row["registry_status_counts"] == {"NO_ENTITLEMENT": 36} and row["source_unknown_rows"] == 0
            and Fraction(row["PNR_units_pre_grant"]) == Fraction(row["terminal_R_usd"]) == Fraction(rec["R_usd"]) == 0
            and row["all_book_claims"] == row["claims_paid_by_terminal"] == rec["paid_claims"]
            and all(Fraction(value) == 0 for value in row["registry_delta_at_fixed_fills"].values()),
            f"{key}: права и выплата по Terra",
        )
        bridge = row["transition_01_to_02_april"]
        days = bridge["amounts"]
        require(
            bridge["positions_unchanged"] and bridge["open_claims_unchanged"] and bridge["unsettled_sales_unchanged"]
            and days["2019-04-01"] == days["2019-04-02"],
            f"{key}: стык 01.04-02.04",
        )
        bridge_pending += Fraction(days["2019-04-01"]["unsettled_sales_usd"]) > 0
        no_entitlement += row["registry_status_counts"]["NO_ENTITLEMENT"]
        nvt += row["ordinary_nvt_status"] == "NO_ENTITLEMENT"
    require(app["registry_checks"] == {"NO_ENTITLEMENT": no_entitlement}
            and app["nvt_checks"] == {"NO_ENTITLEMENT": nvt}, "Охват приложения B")
    return {
        "books": len(subset), "linked_t2_books": app["linked_t2_books"],
        "registry_cases": no_entitlement, "ordinary_nvt_cases": nvt,
        "paid_claims": sum(r["paid_claims"] for r in subset.values()),
        "paid_usd": str(sum(Fraction(r["rights_paid_usd"]) for r in subset.values())),
        "bridge_pending_sales_books": bridge_pending, "terminal_R_usd": "0",
        "delta_nav_usd": "0", "delta_cash_usd": "0", "delta_R_usd": "0", "delta_loss_usd": "0",
    }


def summarize(rows, original, review, settlements, limit, initial):
    losses = {r["key"]: Fraction(r["loss_after_writeoff_usd"]) for r in rows}
    rights = {r["key"]: Fraction(r["R_usd"]) for r in rows}
    status = Counter(r["status"] for r in rows)
    counts = {name: status[name] for name in ("PASS", "FAIL", "UNKNOWN")}
    worst_key = max(losses, key=losses.get)
    worst_new = max((r["key"] for r in rows if r["batch"] != "T1"), key=losses.get)
    by_method = {}
    by_window_and_method = []
    for method in METHODS:
        candidates = [r for r in rows if r["method"] == method]
        key = max(candidates, key=lambda row: losses[row["key"]])["key"]
        by_method[method] = {"key": key, "loss_usd": str(losses[key]), "slack_usd": str(limit - losses[key])}
        for day in (A, B, C):
            book = max((r for r in candidates if r["calendar_origin"] == day), key=lambda row: losses[row["key"]])
            by_window_and_method.append({
                "calendar_origin": day, "method": method, "key": book["key"],
                "loss_usd": book["loss_after_writeoff_usd"], "slack_usd": book["slack_usd"],
            })
    require(
        counts == original["counts"]
        and len(rows) == review["verified_rows"] == settlements["witnesses"]
        and original["confirmed_engine_calls"] == original["attempts"] == original["call_markers"] == 87
        and original["calls_without_result"] == 0 and original["accepted_t1"] == 3
        and Fraction(original["highest_verified_loss_usd"]) == losses[worst_key]
        and review["daily_component_rows"] == sum(b["marks"] for b in review["books"].values()),
        "Счетчики и максимум T2",
    )
    lags = Counter()
    for group in settlements["counts_by_origin"].values():
        lags.update(group)
    require(lags == settlements["settlement_lag_counts"] and sum(lags.values()) == settlements["sale_dates"], "Счетчики S04")
    peak_right = max(rights.values())
    return {
        "counts": counts, "keys": len(rows),
        "distinct_trace_sha256": len({r["trace_sha256"] for r in rows}),
        "checked_calls_t2": original["confirmed_engine_calls"], "new_ledger_calls": 0,
        "max_loss_usd": str(losses[worst_key]), "max_loss_key": worst_key,
        "max_new_loss_usd": str(losses[worst_new]), "max_new_loss_key": worst_new,
        "min_slack_usd": str(limit - losses[worst_key]),
        "worst_by_method": by_method, "worst_by_calendar_method": by_window_and_method,
        "max_R_usd": str(peak_right), "max_R_keys": sorted(key for key, amount in rights.items() if amount == peak_right),
        "rights_positive": dict(Counter(key[:10] for key, amount in rights.items() if amount > 0)),
        "rights_positive_total": sum(amount > 0 for amount in rights.values()),
        "R_total_usd": str(sum(rights.values())),
        "rights_accrued_total_usd": str(sum(Fraction(r["rights_accrued_usd"]) for r in rows)),
        "rights_paid_total_usd": str(sum(Fraction(r["rights_paid_usd"]) for r in rows)),
        "open_claims": sum(r["open_claims"] for r in rows), "paid_claims": sum(r["paid_claims"] for r in rows),
        "unsettled_sales_positive": sum(Fraction(r["unsettled_sales_usd"]) > 0 for r in rows),
        "daily_component_rows": review["daily_component_rows"], "settlement_sale_dates": settlements["sale_dates"],
        "settlement_lags": dict(lags), "initial_usd": str(initial), "loss_limit_usd": str(limit),
        "terminal_equity_haircut": str(EQUITY_HAIRCUT), "worst_price_error": str(WORST_PRICE_ERROR),
        "terminal_equity_retained": str(RETAINED_EQUITY), "target_equity_cap": "1/5",
    }


def compute(base: Path, hq: Path, sol: Path) -> dict:
    """Восстановить сводные суммы, поддержку и точную вероятность превышения"""
    release = sol / T2
    manifest = json.loads(pinned(release / "inputs.json", T2_INPUT_SHA256))
    require(manifest["adapter_commit"] == T2_ADAPTER, "Версия адаптера T2")
    raw = {
        name: pinned(base / CAPS / name, manifest["archived_input_sha256"][name])
        for name in ("protocol.json", "transfer/protocol.json", "paths.json.gz", "transfer/paths.json.gz")
    }
    needed = (
        "t2_status.csv", "independent-review.json", "independent-p.json",
        "law_bounds.json", "summary.json", "appendix_summary.json", "independent-settlement.json",
    )
    evidence = {name: pinned(release / name, manifest["checksums"][name]) for name in needed}
    earlier = {
        name: json.loads(pinned(sol / T1 / name, digest))
        for name, digest in manifest["t1_receipts_sha256"].items()
    }
    queue = read_table(pinned(hq / HQ / "r11/t2_queue.csv", manifest["queue_sha256"]))
    b_keys = read_table(pinned(hq / HQ / "r11b/b_keys.csv", manifest["b_keys_sha256"]))
    plan = json.loads(raw["protocol.json"])
    limit = Fraction(plan["profiles"]["conservative"]["loss_limit_usd"])
    initial = Fraction(plan["initial_usd"])
    confidence = Fraction(plan["profiles"]["conservative"]["confidence"])
    commission = Fraction(plan["commission_bps"]) / 10_000
    require((initial, limit, confidence) == (100_000, 10_000, Fraction(99, 100)), "Порог допуска")
    reference = archive_books(plan, raw, manifest["route_types"])
    review = json.loads(evidence["independent-review.json"])
    phase = json.loads(evidence["independent-p.json"])
    require(
        review["candidate"] == phase["candidate"] == T2_ADAPTER
        and review["inputs_sha256"] == phase["inputs_sha256"] == manifest["physical_preflight_manifest_sha256"]
        and review["new_ledger_calls"] == phase["new_ledger_calls"] == 0,
        "Квитанции денежного ревью",
    )
    t1 = {B + "/0/" + r["book"].replace("-", "/"): r for r in earlier["results.json"]["results"]}
    rows = verify_rows(
        read_table(evidence["t2_status.csv"]), review["books"], reference, plan["families"],
        t1, earlier["independent-review.json"]["books"], earlier["inputs.json"]["adapter_revision"],
        queue, phase["books"], limit, initial, commission,
    )
    probabilities = law_probabilities(rows, plan["families"], limit)
    require(probabilities == json.loads(evidence["law_bounds.json"]) == review["laws"], "12 законов T2")
    terra = audit_terra(
        json.loads(evidence["appendix_summary.json"]), b_keys, rows,
        manifest["terra"]["terra_sha256"]["ordinary_events.csv"],
    )
    settlement = json.loads(evidence["independent-settlement.json"])
    require(settlement["settlement_sha256"] == manifest["settlement_s04_sha256"], "Версия календаря S04")
    return {
        "rows": rows, "laws": probabilities, "terra": terra,
        "summary": summarize(rows, json.loads(evidence["summary.json"]), review, settlement, limit, initial),
    }


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("python -I -B money.py BASE HQ SOL")
    json.dump(compute(*map(Path, sys.argv[1:])), sys.stdout, ensure_ascii=False, sort_keys=True, indent=2)
    print()
