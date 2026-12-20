"""Два объема на одной поданной заявке и сохраненный порядок отсечек."""
from collections import Counter
from decimal import Decimal
from fractions import Fraction

from inputs_a21 import BPS, need, unique


BOOKS = ("historical_standard", "boosted_standard", "markowitz_standard", "boosted_risk_10bp")
SUPPORT = ("paired", "lag_only", "execution_only", "neither")


def integer(value, name):
    number = Decimal(str(value))
    need(number == number.to_integral_value(), f"{name}: количество не целое")
    return int(number)


def apply_cap(q, volume, bp):
    need(bp in BPS and type(q) is int, "Подписанный целый лот и ставка")
    if volume is None:
        return None, None, None
    need(type(volume) is int and volume >= 0, "Объем должен быть неотрицательным целым")
    cap = volume * bp // 10000
    left = min(abs(q), cap)
    return cap, -left if q < 0 else left, abs(q) - left


def min_volume(q, bp):
    need(bp in BPS and type(q) is int and q != 0, "Ненулевой целый лот и ставка")
    return (abs(q) * 10000 + bp - 1) // bp


def books_2020(nominal, alternative):
    need(Decimal(str(alternative["slippage_bps"])) == 10, "Другая цена полезности")
    books = {k: nominal["branches"][k] for k in BOOKS[:3]}
    return {**books, BOOKS[3]: alternative["branch"]}


def support(lag, execution):
    return {
        (True, True): "paired", (True, False): "lag_only",
        (False, True): "execution_only", (False, False): "neither",
    }[lag is not None, execution is not None]


def orders_2020(books, early, execution):
    rows = []
    late = execution["closing_cross_shares"]
    files = unique(execution["crossstats_files"], lambda x: x["date"], "Отчеты исполнения")
    need(files.keys() == late.keys() and len(files) == 12, "Датированные объемы исполнения")
    used_keys = set()
    for name, book in books.items():
        fills = unique(book["fills"], lambda row: (row[0], row[1]), f"{name} исполнения")
        need(len(fills) == book["summary"]["filled_lines"], f"{name}: число исполнений")
        portions = {}
        for signal, _, batch in book["submitted"]:
            for order_in_batch, (sid, original, _) in enumerate(batch, 1):
                key = signal, sid
                need(key not in portions and key in early, f"{name}: повтор или пропуск {key}")
                saved = early[key]
                day, lag = saved["execution"], saved["lag"]
                need(saved["year"] == "2020" and lag < signal < day <= "2020-12-31", f"{key}: окно")
                q = integer(original, key)
                need(q != 0, f"{key}: нулевая подача архивной книги")
                after = late[day].get(sid)
                before = saved["volume"]
                fill_key = day, sid
                fill = fills.get(fill_key)
                executed = None if fill is None else integer(fill[2], key)
                if executed is not None:
                    need(0 < abs(executed) <= abs(q) and executed * q > 0, f"{key}: сохраненное исполнение")
                state = ("no_archived_fill" if fill is None else
                         "full" if executed == q else "partial")
                row = {
                    "book": name, "signal": signal, "row_in_batch": order_in_batch,
                    "security_id": sid, "lag_symbol": saved["prior_symbol"],
                    "lag": lag, "execution": day, "signed_order": q, "archive_fill_signed": executed,
                    "archive_fill_status": state, "coverage": support(before, after),
                    "lag_volume": before, "lag_status": saved["status"],
                    "lag_volume_strict_status": saved["strict_availability"],
                    "lag_gap_reason": saved["missing_reason"], "lag_version_utc": saved["statement_version_utc"],
                    "lag_report_sha256": saved["report_sha256"], "execution_volume": after,
                    "execution_status": "retrospective_Q" if after is not None else "no_admitted_auction_volume",
                    "execution_report_sha256": files[day]["sha256"],
                }
                for bp in BPS:
                    for side, volume in (("lag", before), ("execution", after)):
                        cap, quantity, cut = apply_cap(q, volume, bp)
                        row[f"{side}_cap_{bp}bp"] = cap
                        row[f"{side}_quantity_{bp}bp"] = quantity
                        row[f"{side}_cut_{bp}bp"] = cut
                    if row["coverage"] == "paired":
                        diff = abs(row[f"execution_quantity_{bp}bp"]) - abs(row[f"lag_quantity_{bp}bp"])
                    else:
                        diff = None
                    row[f"execution_minus_lag_abs_{bp}bp"] = diff
                used_keys.add(key)
                portions[key] = row
        need(len(portions) == book["summary"]["submitted_lines"], f"{name}: число подач")
        need(fills.keys() <= {(x["execution"], x["security_id"]) for x in portions.values()},
             f"{name}: исполнение без подачи")
        rows.extend(portions.values())
    need(len(rows) == 597 and used_keys == {k for k, x in early.items() if x["year"] == "2020"}
         and len(used_keys) == 214, "597 заявок, 214 ключей")
    return rows


def coverage_2020(rows, names):
    totals = []
    for name in (*names, "all_books"):
        data = rows if name == "all_books" else [x for x in rows if x["book"] == name]
        for group in ("all", *SUPPORT):
            part = data if group == "all" else [x for x in data if x["coverage"] == group]
            state = Counter(x["archive_fill_status"] for x in part)
            totals.append({
                "book": name, "coverage": group, "rows": len(part),
                "distinct_signal_issue_keys": len({(x["signal"], x["security_id"]) for x in part}),
                "distinct_signals": len({x["signal"] for x in part}),
                "submitted_abs_shares": sum(abs(x["signed_order"]) for x in part),
                "buys": sum(x["signed_order"] > 0 for x in part),
                "sells": sum(x["signed_order"] < 0 for x in part),
                "archived_full": state["full"], "archived_unfilled": state["no_archived_fill"],
                "archived_partial": state["partial"],
                "lag_late_rows": sum(x["lag_status"] == "Q_late" for x in part),
                "lag_missing_prior_symbol_rows": sum(x["lag_status"] == "unknown_missing_prior_symbol" for x in part),
            })
    return totals


def ratio(a, b):
    return str(Fraction(a, b)) if b else None


def paired_stats(rows, names):
    paired = [x for x in rows if x["coverage"] == "paired"]
    stats = []
    for name in (*names, "all_books"):
        data = paired if name == "all_books" else [x for x in paired if x["book"] == name]
        data = sorted(data, key=lambda x: (x["signal"], names.index(x["book"]), x["row_in_batch"]))
        shares = sum(abs(x["signed_order"]) for x in data)
        for bp in BPS:
            stem = f"{bp}bp"
            differences = [(x, x[f"execution_minus_lag_abs_{stem}"]) for x in data]
            first = next((x for x, change in differences if change), None)
            item = {
                "book": name, "bp": bp, "rows": len(data), "submitted_abs_shares": shares,
                "execution_larger_rows": sum(n > 0 for _, n in differences),
                "execution_larger_shares": sum(max(0, n) for _, n in differences),
                "execution_smaller_rows": sum(n < 0 for _, n in differences),
                "execution_smaller_shares": sum(max(0, -n) for _, n in differences),
                "same_rows": sum(n == 0 for _, n in differences),
                "execution_minus_lag_abs_shares": sum(n for _, n in differences),
                "first_book": first["book"] if first else None,
                "first_signal": first["signal"] if first else None,
                "first_execution": first["execution"] if first else None,
                "first_issue": first["security_id"] if first else None,
                "first_signed_order": first["signed_order"] if first else None,
                "first_lag_quantity": first[f"lag_quantity_{stem}"] if first else None,
                "first_execution_quantity": first[f"execution_quantity_{stem}"] if first else None,
            }
            item["execution_larger_row_fraction"] = ratio(item["execution_larger_rows"], len(data))
            item["execution_smaller_row_fraction"] = ratio(item["execution_smaller_rows"], len(data))
            item["execution_larger_share_fraction"] = ratio(item["execution_larger_shares"], shares)
            item["execution_smaller_share_fraction"] = ratio(item["execution_smaller_shares"], shares)
            for side in ("lag", "execution"):
                cuts = [x[f"{side}_cut_{stem}"] for x in data]
                cut_lines = sum(n > 0 for n in cuts)
                cut_shares = sum(cuts)
                item[f"{side}_cut_rows"] = cut_lines
                item[f"{side}_cut_shares"] = cut_shares
                item[f"{side}_size_refusals"] = sum(x[f"{side}_quantity_{stem}"] == 0 for x in data)
                item[f"{side}_cut_row_fraction"] = ratio(cut_lines, len(data))
                item[f"{side}_cut_share_fraction"] = ratio(cut_shares, shares)
            stats.append(item)
    return stats


def orders_2021(archive, early):
    need(archive["volume_bps"] == 1 and Fraction(archive["equity_cap"]) == Fraction(1, 20),
         "Архивный порядок 5% и 1 б.п.")
    saved = archive["arms"]["equity_then_volume_1bp"]["volume_decisions"]
    rows = []
    for signal, batch in sorted(saved.items()):
        for x in batch["orders"]:
            key = signal, x["security_id"]
            cap = early[key]
            q = integer(x["quantity_before_limits"], key)
            after = integer(x["quantity_after_equity"], key)
            final = integer(x["quantity_after_volume_limit"], key)
            need(cap["year"] == "2021" and (q > 0 and 0 <= after <= q or q < 0 and after == q),
                 f"{key}: отсечка 5% только по покупкам")
            volume = cap["volume"]
            need(x["lag_volume"] == volume and x["ceiling_share_count"] == apply_cap(q, volume, 1)[0],
                 f"{key}: записанный объем и потолок")
            expected = apply_cap(after, volume, 1)[1] if volume is not None else after
            need(final == expected, f"{key}: порядок ограничений")
            group = ("check_Q" if volume is not None else "unresolved_active" if after else "already_zero")
            need(cap["scope"] == group, f"{key}: класс покрытия 2021")
            row = {
                "signal": signal, "security_id": key[1], "prior_symbol": cap["prior_symbol"],
                "lag": cap["lag"], "execution": cap["execution"], "scope": group,
                "volume_status": cap["status"], "unknown_reason": cap["missing_reason"],
                "quantity_before_5pct": q, "quantity_after_5pct": after, "archive_after_1bp": final,
                "lag_volume": volume, "strict_availability": cap["strict_availability"],
                "lag_report_sha256": cap["report_sha256"],
            }
            for bp in BPS:
                for stage, quantity in (("before", q), ("after", after)):
                    _, left, cut = apply_cap(quantity, volume, bp)
                    bound = min_volume(quantity, bp) if group == "unresolved_active" else None
                    if bound is not None:
                        need(apply_cap(quantity, bound - 1, bp)[1] != quantity
                             and apply_cap(quantity, bound, bp)[1] == quantity,
                             f"{key}: минимальный объем {stage}, {bp}")
                    row[f"{stage}_quantity_at_{bp}bp"] = left
                    row[f"{stage}_cut_{bp}bp"] = cut
                    row[f"{stage}_min_volume_{bp}bp"] = bound
            rows.append(row)
    by_key = unique(rows, lambda r: (r["signal"], r["security_id"]), "2021")
    counts = dict(Counter(x["scope"] for x in rows))
    need(len(saved) == 12 and len(by_key) == 155
         and by_key.keys() == {k for k, r in early.items() if r["year"] == "2021"}
         and counts == {"check_Q": 34, "unresolved_active": 103, "already_zero": 18}, "Поддержка 2021")
    expd = by_key["2020-12-31", "CUSIP.302130109"]
    need((expd["lag_volume"], expd["quantity_before_5pct"], expd["quantity_after_5pct"], expd["archive_after_1bp"])
         == (77238, 23, 1, 1), "Контроль EXPD 2021")
    summary = {"scope": counts}
    for stage in ("before", "after"):
        known = [r for r in rows if r["scope"] == "check_Q"]
        active = [r for r in rows if r["scope"] == "unresolved_active"]
        for bp in BPS:
            values = [r[f"{stage}_min_volume_{bp}bp"] for r in active]
            cuts = [r[f"{stage}_cut_{bp}bp"] for r in known]
            summary[f"{stage}_{bp}bp"] = {
                "known_cut_rows": sum(x > 0 for x in cuts), "known_cut_shares": sum(cuts),
                "active_unknown_minimum_volume_range": [min(values), max(values)],
            }
    return rows, summary
