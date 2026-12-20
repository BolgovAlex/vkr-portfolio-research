"""Независимая сверка R18 из Git, без импорта авторского расчета."""

from collections import Counter, defaultdict
from csv import DictReader
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from json import loads
from math import floor
from pathlib import Path
from subprocess import check_output

ROOT = Path(check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
REV = "25cf6510e52a5802d69e17bd1068d788a2188588"
RELEASE = "research/hq_reviews/r18/"
HQ = "research/hq_reviews/r17/"
MOP = "research/mop_dynamic_policy/"
A25 = MOP + "observed_revaluation_a25/output/"
FEE = Fraction(3, 10000)
CAPITAL_LIMIT = Fraction(4, 5)
NAME_LIMIT = Fraction(1, 10)
ONE = Fraction(1)


def git_bytes(path):
    return check_output(["git", "show", f"{REV}:{path}"], cwd=ROOT)


PINS = loads(git_bytes(RELEASE + "inputs.json"))


def table(path, *key_columns):
    raw = git_bytes(path)
    if not path.startswith(RELEASE):
        assert sha256(raw).hexdigest() == PINS[path], path
    records = list(DictReader(StringIO(raw.decode("utf8"))))
    if not key_columns:
        return records
    indexed = {tuple(row[name] for name in key_columns): row for row in records}
    assert len(indexed) == len(records), path
    return indexed


def exposed_slack(total, value, cap):
    return cap * total - value


def radius(start, worst):
    if start < 0:
        return None
    if worst < 0:
        return start / (start - worst)
    return ONE


def optional(r, name):
    return Fraction(r[name]) if r[name] else None


def slots(rows):
    by_key = defaultdict(dict)
    for row in rows:
        key = (row["model"], row["signal"], row["rule"])
        issue = row["security_id"]
        assert issue not in by_key[key], (key, issue)
        by_key[key][issue] = (
            int(row["held"]),
            Fraction(row["mark"]),
            int(row["sent"]),
            optional(row, "limit"),
        )
    return by_key


def expected_rows(label, key, r, value, tightest):
    digits = r["radius_bp"]
    assert optional(r, "radius") == value, (label, key)
    assert r["tightest"] == tightest, (label, key)
    assert digits == ("" if value is None else f"{float(10000 * value):.6f}"), key
    for bp in (1, 10, 100):
        expected = value is not None and value >= Fraction(bp, 10000)
        assert int(r[f"safe_{bp}bp"]) == expected, key


def observed(packets):
    stages = table(A25 + "stages.csv", "model", "signal", "stage")
    issues = table(A25 + "issues.csv", "model", "signal", "security_id")
    orders = table(A25 + "orders.csv", "model", "signal", "security_id")
    breakdown = table(A25 + "decomposition.csv", "model", "signal")
    reported = table(RELEASE + "close.csv", "model", "signal")
    reported_issues = table(RELEASE + "constraints.csv", "model", "signal", "constraint")
    payment = defaultdict(Fraction)
    claim = defaultdict(Fraction)
    for event in table(A25 + "cash_events.csv"):
        key = (event["model"], event["signal"])
        assert key in reported and event["execution"] == reported[key]["execution"], key
        value = Fraction(event["amount_usd"])
        assert value == Fraction(event["usd_per_share"]) * int(event["units_before_ex"]), key
        if event["type"] == "dividend_entitlement":
            issue = event["security_id"]
            units = packets[key + ("archive",)][issue][0]
            assert event["effective_date"] == event["execution"] and int(event["units_before_ex"]) == units
            claim[key] += value
        else:
            assert event["type"] == "dividend_payment", key
            payment[key] += value
    counts, matched, crossing = Counter(), Counter(), []
    assert len(reported) == 36 and len(stages) == 216
    for key, result in reported.items():
        positions = packets[key + ("archive",)]
        start, post_trade, close = (stages[key + (phase,)] for phase in ("start", "trade_price_fee", "close"))
        detail = breakdown.pop(key)
        for phase in (start, post_trade, close):
            assert phase["status"] == "exact" and phase["execution"] == result["execution"]
        securities_start = {issue: held * mark for issue, (held, mark, _, _) in positions.items()}
        expected_stock_start = sum(securities_start.values())
        settled = Fraction(start["settled_usd"])
        pending = Fraction(start["pending_sales_usd"])
        rights = Fraction(start["rights_usd"])
        assert expected_stock_start + settled + pending + rights == Fraction(start["nav_usd"]), key
        post_assets, close_assets, drift = {}, {}, []
        buys, sales = Fraction(0), Fraction(0)
        for issue, (held, mark, submitted, limit) in positions.items():
            pos_key = key + (issue,)
            units = held
            line = issues.pop(pos_key)
            if submitted:
                order = orders.pop(pos_key)
                fill = int(order["archived_fill"])
                assert (fill == submitted and order["status"] == "full") or (
                    fill == 0 and order["status"] == "no_archived_fill"
                ), pos_key
                assert (
                    int(order["signed_order"]),
                    Fraction(order["order_limit_usd"]),
                    int(order["held_at_signal"]),
                    Fraction(order["signal_mark_usd"]),
                    order["execution"],
                ) == (submitted, limit, held, mark, result["execution"]), pos_key
                fee = Fraction(order["commission_usd"])
                if fill:
                    deal = Fraction(order["fill_price_usd"])
                    assert fee == abs(fill) * deal * FEE and fill * (deal - limit) <= 0, pos_key
                    if fill > 0:
                        buys += deal * fill + fee
                    else:
                        sales += deal * -fill - fee
                else:
                    assert fee == 0 and not order["fill_price_usd"], pos_key
                units += fill
                matched[order["status"]] += 1
            assert (
                int(line["verified_close_units"])
                == int(line["units_fixed_quantities"])
                == held + int(line["archived_fill"])
                == units
            ), pos_key
            assert int(line["held_at_signal"]) == held and Fraction(line["signal_mark_usd"]) == mark
            assert units >= 0
            post_assets[issue] = units * mark
            close_assets[issue] = units * Fraction(line["close_mark_usd"]) if units else Fraction(0)
            if units:
                drift.append(abs(close_assets[issue] / post_assets[issue] - 1))
        assert (
            Fraction(detail["actual_buy_cost_usd"]) == buys
            and Fraction(detail["actual_sale_net_usd"]) == sales
        )
        trade_cash = settled - buys
        trade_pending = pending + sales
        transfer = Fraction(detail["released_old_sales_usd"])
        assert (trade_cash, trade_pending, rights) == tuple(
            Fraction(post_trade[name]) for name in ("settled_usd", "pending_sales_usd", "rights_usd")
        ), key
        assert (
            trade_cash + payment[key] + transfer,
            trade_pending - transfer,
            rights - payment[key] + claim[key],
        ) == tuple(Fraction(close[name]) for name in ("settled_usd", "pending_sales_usd", "rights_usd")), key
        nonstock = trade_cash + trade_pending + rights
        mid_nav = nonstock + sum(post_assets.values())
        base_nav = mid_nav + claim[key]
        close_nav = nonstock + claim[key] + sum(close_assets.values())
        assert Fraction(post_trade["nav_usd"]) == mid_nav and Fraction(close["nav_usd"]) == close_nav, key
        assert Fraction(detail["archive_close_nav_usd"]) == close_nav
        assert Fraction(detail["archive_close_equity_usd"]) == sum(close_assets.values())
        assert Fraction(detail["new_claim_usd"]) == claim[key]
        assert nonstock > 0 and Fraction(result["new_claim"]) == claim[key]

        sizes, sizes_pre_claim, endpoints, breaches = {}, {}, [], []
        for issue in (*positions, "ALL"):
            focus = tuple(positions) if issue == "ALL" else (issue,)
            cap = CAPITAL_LIMIT if issue == "ALL" else NAME_LIMIT

            def slack(nav, values, focus=focus, cap=cap):
                return exposed_slack(nav, sum(values[j] for j in focus), cap)

            up = {j: 2 * post_assets[j] if j in focus else Fraction(0) for j in positions}
            base = slack(base_nav, post_assets)
            edge = slack(nonstock + claim[key] + sum(up.values()), up)
            end = slack(close_nav, close_assets)
            old = slack(mid_nav, post_assets)
            cross = base / (base - end) if base >= 0 and end < 0 else None
            expected = reported_issues.pop(key + (issue,))
            assert Fraction(expected["base_slack"]) == base and Fraction(expected["close_slack"]) == end
            assert (
                Fraction(expected["pre_claim_slack"]) == old
                and Fraction(expected["sensitivity"]) == base - edge
            )
            assert optional(expected, "cross_fraction") == cross, (key, issue)
            sizes[issue] = radius(base, edge)
            sizes_pre_claim[issue] = radius(old, edge - cap * claim[key])
            assert optional(expected, "safe_radius") == sizes[issue]
            common_values = {j: 2 * value for j, value in post_assets.items()}
            doubled = slack(nonstock + claim[key] + sum(common_values.values()), common_values)
            assert optional(expected, "common_radius") == radius(
                base, min(doubled, cap * (nonstock + claim[key]))
            )
            if issue != "ALL" and post_assets[issue]:
                single = {**post_assets, issue: 2 * post_assets[issue]}
                assert optional(expected, "single_radius") == radius(
                    base, slack(nonstock + claim[key] + sum(single.values()), single)
                )
            else:
                assert not expected["single_radius"]
            if cross is not None:
                endpoints.append((cross, issue))
            if base < 0:
                breaches.append((base, issue))
            assert Fraction(result["max_move"]) == max(drift)
            if key[1] == "2019-12-31" and issue == "CUSIP.256677105":
                assert positions[issue][1] == Fraction("155.98")
                assert close_assets[issue] == 64 * Fraction("156.54")
                crossing.append((key[0], float(base), float(end)))
        close_ok = int(min(Fraction(close[tag]) for tag in ("risk_slack_usd", "name_slack_usd")) >= 0)
        start_ok = int(min(Fraction(start[tag]) for tag in ("risk_slack_usd", "name_slack_usd")) >= 0)
        assert int(result["start_ok"]) == start_ok and int(result["close_ok"]) == close_ok, key
        pre = None if None in sizes_pre_claim.values() else min(sizes_pre_claim.values())
        assert optional(result, "pre_claim_radius") == pre
        if breaches:
            expected_rows("A25", key, result, None, min(breaches)[1])
            assert (
                result["status"] == "ALREADY_OVER" and not result["first_cross"] and not result["first_issue"]
            )
        else:
            answer, nearest = min((value, issue) for issue, value in sizes.items())
            expected_rows("A25", key, result, answer, nearest)
            assert result["status"] == "SAFE_THROUGH"
            first, target = min(endpoints, default=(None, ""))
            assert (optional(result, "first_cross"), result["first_issue"]) == (first, target), key
        counts[start_ok, not breaches, close_ok] += 1
    assert matched == {"full": 442, "no_archived_fill": 23}
    assert not orders and not reported_issues and not issues and not breakdown
    return counts, crossing


def joint(packets):
    r17 = {
        (r["model"], r["signal"], r["rule"]): r for r in table(HQ + "limits.csv") if r["scenario"] == "start"
    }
    n4 = {
        (r["model"], r["signal"], r["rule"], r["prices"]): r
        for r in table(MOP + "robust_buy_reduction_n4/results/frontiers.csv")
        if r["criterion"] == "strict"
    }
    reports = table(RELEASE + "joint.csv", "model", "signal", "rule", "prices")
    assert set(n4) == set(reports) and len(n4) == 96
    facts = Counter()
    for key, published in reports.items():
        reference = n4[key]
        assert published["alpha"] == reference["last_package_left"]
        assert published["n4_status"] == reference["status"]
        if reference["status"].startswith("STOP"):
            expected_rows("N4", key, published, None, "")
            assert published["status"] == "N4_STOP" and not published["filled_ids"]
            facts["STOP"] += 1
            continue
        r = Fraction(published["radius"])
        assert 0 <= r <= 1 and published["status"] == "SAFE_THROUGH"
        block = packets[key[:3]]
        before = r17[key[:3]]
        nonstock_before = Fraction(before["nav_usd"]) - sum(h * mark for h, mark, _, _ in block.values())
        alpha = Fraction(reference["last_package_left"])
        deal = {}
        for issue, (h, mark, submitted, limit) in block.items():
            q = floor(alpha * submitted) if submitted > 0 else submitted
            trade = limit if key[-1] == "limit" and submitted else mark
            assert h + q >= 0
            deal[issue] = (h, mark, q, trade)
        max_cost = sum(q * trade * (1 + FEE) for _, _, q, trade in deal.values() if q > 0)
        assert nonstock_before > max_cost
        assert Fraction(before["cash_usd"]) - max_cost == Fraction(reference["cash_min_usd"])
        scenario = set(filter(None, published["filled_ids"].split("|")))
        assert scenario <= {i for i, t in deal.items() if t[2]}
        anchors = {}
        edges = {}
        successor = None
        for target in (*block, "ALL"):
            cap = CAPITAL_LIMIT if target == "ALL" else NAME_LIMIT

            def component(issue, h, mark, trade, delta, scale, target=target, cap=cap):
                # Считаем прямую стоимость в выбранном углу цен и исполнения
                inside = issue == target or target == "ALL"
                new_mark = mark * (1 + scale if inside else 1 - scale)
                nonstock_addition = -delta * trade - abs(delta) * trade * FEE
                wealth = nonstock_addition + (h + delta) * new_mark
                return exposed_slack(wealth, (h + delta) * new_mark if inside else 0, cap)

            anchors[target] = cap * nonstock_before
            edges[target] = cap * nonstock_before
            for issue, (h, mark, q, trade) in deal.items():
                anchors[target] += min(component(issue, h, mark, trade, d, 0) for d in (0, q))
                edges[target] += min(component(issue, h, mark, trade, d, r) for d in (0, q))
            if target == published["tightest"]:
                # Свидетель действует непосредственно, без повторного выбора исполнений
                for degree in (r, (r + 1) / 2):
                    exact = cap * nonstock_before + sum(
                        component(issue, h, mark, trade, q if issue in scenario else 0, degree)
                        for issue, (h, mark, q, trade) in deal.items()
                    )
                    if degree == r:
                        assert exact == edges[target], (key, target, exact, edges[target])
                    elif r < 1:
                        successor = exact
        assert min(edges.values()) >= 0, key
        assert anchors.pop("ALL") == Fraction(reference["risky_slack_usd"]), key
        assert min(anchors.values()) == Fraction(reference["name_slack_usd"]), key
        if r < 1:
            assert edges[published["tightest"]] == 0 and successor is not None and successor < 0, key
        expected_rows("N4", key, published, r, published["tightest"])
        facts["CERTIFIED"] += 1
        for bp in (1, 10, 100):
            facts[bp] += int(r >= Fraction(bp, 10000))
    return facts


if __name__ == "__main__":
    packets = slots(table(HQ + "packets.csv"))
    counts, dg = observed(packets)
    robust = joint(packets)
    assert sum(counts.values()) == 36
    print("A25: 36 пакетов, 666 выпусков в пакетах, 465 заявок, 442 исполнения")
    print("A25: старт / до переоценки / закрытие", sorted(counts.items()))
    print("DG: запас до и после закрытия, USD", sorted(dg))
    print("N4: проверены все целые исполнения через углы, включая свидетель выхода за границу")
    print("N4: 96 сочетаний и границы 1, 10, 100 б.п.", dict(robust))
