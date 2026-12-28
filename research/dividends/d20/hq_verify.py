"""Штаб R15. Проверка готовых лент без импорта торгового движка"""
import argparse
import csv
import hashlib
import io
import json
import zipfile
from fractions import Fraction
from datetime import datetime
from decimal import Decimal as D, getcontext
from pathlib import Path

import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
PINS = json.loads((HERE / "inputs.json").read_bytes())
NAMES = ("historical_standard", "boosted_standard", "markowitz_standard")
END = "2020-12-30"
getcontext().prec = 45


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked(root, pin):
    data = (root / pin["path"]).read_bytes()
    if digest(data) != pin["sha256"]:
        raise ValueError(pin["path"])
    return data


def table(columns, rows):
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(columns.split())
    writer.writerows(rows)
    return stream.getvalue().encode()


def rows(data):
    return csv.DictReader(io.StringIO(data.decode("utf-8-sig")))


def pack_a20(root):
    source = {k: checked(root, v) for k, v in PINS["a20_tables"].items()}
    dates = {x["lag"]: x for x in rows(source["dates"])}
    result = []
    for year in ("2020", "2021"):
        for x in rows(source["lag_" + year]):
            day = dates[x["lag"]]
            assert x["source_sha256"] == day["sha256"]
            assert all(x[k] == day[k] for k in ("signal", "signal_at_utc", "planned_session"))
            assert not x["first_publication_utc"]
            status = x["volume_status"]
            limits = (None, None)
            if status == "Q_positive":
                assert x["reported_listing_market"] == "Q"
                assert x["earlier_symbol"] == x["signal_symbol"] == x["execution_symbol"] != ""
                if datetime.fromisoformat(x["ftp_mdtm_utc"].replace("Z", "+00:00")) > datetime.fromisoformat(x["signal_at_utc"]):
                    assert x["next_session_assumption"] == "blocked_current_version_after_signal"
                    status = "Q_late"
                else:
                    assert x["next_session_assumption"] == "assumed_next_session_not_proven"
                    volume = int(x["nasdaq_q_closing_shares"])
                    assert volume > 0
                    limits = (volume // 10000, volume // 1000)
                    status = "Q_conditional"
            result.append((year, x["lag"], x["signal"], x["planned_session"], x["security_id"],
                           x["earlier_symbol"], x["scope"], status, *limits, day["sha256"]))
    return table("year lag signal execution security_id prior_symbol scope status cap_1bp cap_10bp report_sha256", result)


def submitted(book):
    orders = [(d, sid, int(q)) for d, _, batch in book["submitted"] for sid, q, _ in batch]
    assert len(orders) == len({(d, s) for d, s, q in orders}) == book["summary"]["submitted_lines"]
    assert all(q for d, s, q in orders)
    return orders


def calendar_inputs(data):
    sessions = {x["session_date"]: x["monthly_signal_at_utc"] for x in rows(data["ses"])
                if "2018-12-01" <= x["session_date"] <= "2021-12-31"}
    days = sorted(sessions)
    dates = {s: (days[i-1], sessions[s], days[i+1]) for i, s in enumerate(days[1:-1], 1) if sessions[s]}
    books = json.loads(data["orders19"])["books"]
    keys = [(s, i) for book in books.values() for s, i, _ in submitted(book)]
    assert len(keys) == 584 and len(set(keys)) == 218
    archive = {x["date"] for x in json.loads(data["cnn"])}
    out = []
    for s, i in sorted(set(keys)):
        lag, cut, execution = dates[s]
        assert lag < s < execution and lag not in archive and execution in archive
        out.append((lag, s, cut, execution, i))
    return dates, table("lag signal signal_at_utc execution security_id", out)


def capacity(data, books, dates, source):
    lookup = {}
    for x in rows(source):
        key = (x["signal"], x["security_id"])
        assert key not in lookup
        lag, _, execution = dates[key[0]]
        assert (lag, execution) == (x["lag"], x["execution"])
        assert execution.startswith(x["year"])
        available = x["status"] == "Q_conditional"
        assert all(bool(x[col]) == available for col in ("cap_1bp", "cap_10bp"))
        lookup[key] = x
    assert len(lookup) == 369
    after = json.loads(data["a_res"])["arms"]["equity_then_volume_1bp"]["volume_decisions"]
    volumes = json.loads(data["execution"])["closing_cross_shares"]
    panels = {k: submitted(book) for k, book in books.items()}
    panels["boosted_risk_10bp"] = submitted(json.loads(data["sli20"])["branch"])
    assert sum(map(len, panels.values())) == 597
    for field in ("quantity_before_limits", "quantity_after_equity"):
        panels[field] = [(d, x["security_id"], x[field]) for d, batch in after.items() for x in batch["orders"]]
    for d, batch in after.items():
        for x in batch["orders"]:
            row = lookup[d, x["security_id"]]
            assert x["quantity_after_equity"] == x["quantity_after_volume_limit"]
            if x["lag_volume"] is not None:
                assert int(row["cap_1bp"]) == x["lag_volume"] // 10000
                assert int(row["cap_10bp"]) == x["lag_volume"] // 1000
            else:
                assert row["scope"] == ("unresolved_active" if x["quantity_after_equity"] else "already_zero")
    stats, cases, seen = [], [], set()
    for name, orders in panels.items():
        year = "2021" if name.startswith("quantity_") else "2020"
        assert len({(s, i) for s, i, q in orders}) == len(orders)
        for bp in (1, 10):
            covered, clipped = [], []
            for s, i, q in orders:
                seen.add((s, i))
                x = lookup[s, i]
                assert x["year"] == year
                if x["status"] != "Q_conditional":
                    continue
                cap = int(x[f"cap_{bp}bp"])
                covered.append(abs(q))
                if abs(q) > cap:
                    clipped.append(abs(q) - cap)
                    if year == "2020" and bp == 10:
                        ex = volumes[x["execution"]][i]
                        cases.append((name, x["lag"], s, x["execution"], i, x["prior_symbol"],
                                      q, cap, abs(q)-cap, ex//1000, max(0, abs(q)-ex//1000)))
            stats.append((year, name, bp, len(orders), len(covered), sum(v > 0 for v in covered),
                          sum(covered), len(clipped), sum(clipped)))
    assert seen == lookup.keys()
    return {
        "capacity.csv": table("year series bp rows covered active_covered shares clipped_rows cut_shares", stats),
        "sales_10bp.csv": table("series lag signal execution security_id symbol signed_order lag_cap lag_cut ex_cap ex_cut", cases),
    }


def dividends(data, books):
    ids = {i for book in books.values() for _, i, *_ in book["fills"]}
    filters = [("signal_date", ">=", datetime(2019, 12, 31)), ("signal_date", "<=", datetime(2020, 11, 30)),
               ("date", "<=", datetime(2020, 12, 31)), ("security_id", "in", sorted(ids))]
    overlay = {(r["date"], r["security_id"]): r for r in rows(data["overlay"])}
    terms = {}
    for layer in ("events", "corrections"):
        for x in pq.read_table(io.BytesIO(data[layer]), filters=filters).to_pylist():
            day, sid = x["date"].date().isoformat(), x["security_id"]
            units = tuple(sum(int(q) for dt, i, q, *_ in b["fills"] if i == sid and dt < day)
                          for b in books.values())
            assert min(units) >= 0
            if not any(units):
                continue
            assert x["event_type"] == "dividends" and not x["basis_failure"]
            k = day, sid
            if k in overlay:
                z = overlay[k]
                assert z["symbol"] == x["source_symbol"]
                value = (z["symbol"], D(z["amount_usd"]), z["pay_date"], z["evidence_grade"], units)
            elif x["cash_failure"]:
                terms.setdefault(k, None)
                continue
            else:
                value = (x["source_symbol"], D(str(x["cash_usd"])), x["payable_on"].date().isoformat(),
                         x["cash_source_grade"], units)
            # У соседних сигналов бывает один и тот же ex, CAG 03.08.2020
            assert terms.get(k) in (None, value)
            terms[k] = value
    assert len(terms) == 50 and all(terms.values())
    accounts = {}
    for j, (name, book) in enumerate(books.items()):
        claims = [(date, pay, cash * count[j]) for (date, _), (_, cash, pay, _, count)
                  in terms.items() if count[j]]
        released = [(p, v) for _, p, v in claims if p <= "2020-12-31"]
        assert len(released) == book["accounting"]["released_dividend_claims"]
        assert sum(v for _, v in released) == D(book["accounting"]["gross_distributions_usd"])
        for row in book["daily"]:
            held = [v for ex, pay, v in claims if ex <= row["date"] < pay]
            assert len(held) == row["receivable_count"]
            assert sum(held) == D(row["dividend_receivables_usd"])
        accounts[name] = dict(claims=len(claims), released=len(released), marks=len(book["daily"]))
    out = [(ex, sid, symbol, amount, pay, grade) for (ex, sid), (symbol, amount, pay, grade, _)
           in sorted(terms.items())]
    return accounts, table("ex_date security_id symbol model_usd_per_share model_pay_date source_grade", out)


def lots(data, books):
    # Расстояние до текущего количества акций по сохраненной цели, без допуска в округлении
    signals = list(books[NAMES[0]]["signals"])
    assert len(signals) == 12 and all(list(b["signals"]) == signals for b in books.values())
    days = [datetime.fromisoformat(d) for d in signals]
    marks = {}
    for x in pq.read_table(io.BytesIO(data["marks"]),
                           columns=["date", "security_id", "nominal_close_candidate_usd", "basis_failure"],
                           filters=[("signal_date", ">=", days[0]), ("date", "in", days)]).to_pylist():
        if x["basis_failure"] or x["nominal_close_candidate_usd"] is None:
            continue
        key = x["date"].date().isoformat(), x["security_id"]
        marks.setdefault(key, set()).add(Fraction(str(x["nominal_close_candidate_usd"])))
    found = []
    for name, book in books.items():
        sent = {(d, i): q for d, i, q in submitted(book)}
        ledger = {x["date"]: x for x in book["daily"]}
        total = 0
        for d, state in book["signals"].items():
            value = 0
            local = {i: int(q) for i, q, _ in state["full_local_orders"]}
            assert D(state["nav_usd"]) == D(ledger[d]["nav_usd"])
            for i, count in state["positions"].items():
                price, = marks[d, i]
                value += int(count) * price
                total += 1
                gap = Fraction(state["nav_usd"]) * Fraction(state["targets"][i]) / price - int(count)
                if abs(gap) < Fraction(4, 10**13):
                    order = gap.numerator // gap.denominator
                    assert local.get(i, 0) == sent.get((d, i), 0) == order
                    found.append((name, d, i, count, price, gap, order))
            assert value == Fraction(ledger[d]["marked_positions_usd"])
        assert total == {"historical_standard": 129, "boosted_standard": 88, "markowitz_standard": 121}[name]
    return table("series signal security_id held price_usd target_shares_minus_held signed_order", found)


def receipt(book):
    # Сериализация annual_replay, только через 30.12.2020
    fields = {"signals": {s: v for s, v in book["signals"].items() if s <= END},
              "daily": [x for x in book["daily"] if x["date"] <= END]}
    for f in ("submitted", "fills"):
        fields[f] = [x for x in book[f] if x[0] <= END]
    return {f: digest(json.dumps(x, sort_keys=True, ensure_ascii=False).encode()) for f, x in fields.items()}


def risk(annual, books):
    h, b, m = NAMES
    assert annual["market_weights"] == {"0": "1/9", "1": "4/9", "2": "4/9"}
    assert annual["calendar"] == dict(origin="2019-12-31", terminal=END, marks=253, transitions=252)
    for k in (b, h):
        original = receipt(books[k])
        assert original == annual["nominal_prefix"][k]["ledger_sha256"]
        assert original == annual["zero_price_replacement"][k]["ledger_sha256"]
    out, gains, gaps = [], [], []
    for path, weight in annual["market_weights"].items():
        group = annual["books"][path]
        assert m not in group
        for key in (b, h):
            one = group[key]
            assert one["status"] == "complete" and one["decisions"] == 12 and one["sessions"] == 253
            assert one["last_reconciled_date"] == END and D(one["accounting"]["maximum_nav_error_usd"]) == 0
        bb, hh = (group[k]["accounting"] for k in (b, h))
        assert all(D(x["ending_unsettled_sales_usd"]) == 0 for x in (bb, hh))
        assert D(bb["ending_receivables_usd"]) == 0
        vb, vh, rh = D(bb["terminal_nav_usd"]), D(hh["terminal_nav_usd"]), D(hh["ending_receivables_usd"])
        assert 0 < rh < vh < vb
        assert (vb < 75000) == (vh-rh < 75000) == (vh < 75000) == (path == "0")
        gain = (vb/vh).ln() * 10000
        gaps.append(vb-vh)
        gains.append(gain)
        out.append((path, weight, vb, vh, rh, vb-vh, vb-vh+rh, f"{gain:.9f}"))
    meta = dict(min_advantage_usd=str(min(gaps)), min_growth_bp=f"{min(gains):.9f}",
                identity_M_reference_only=receipt(books[m]), M04_M=None)
    return meta, table("path weight B_nav H_nav H_rights min_B_minus_H max_B_minus_H min_log_bp", out)


def check_external(root, archive, annual, nominal):
    with zipfile.ZipFile(archive) as z:
        for report in (nominal, annual):
            for x in [report["code"], report["protocol"], *report["inputs"]]:
                if x["path"].startswith("data/release_v1/dividends/raw/"):
                    assert z.namelist().count(x["path"]) == 1
                    assert digest(z.read(x["path"])) == x["sha256"]
                else:
                    checked(root, x)
            print("OK", report["code"]["path"], len(report["inputs"]), "+ code + protocol")


def main():
    if not __debug__:
        raise RuntimeError("Нужны включенные проверки assert")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("--a20", type=Path, help="Корень локальной сдачи A20")
    parser.add_argument("--raw", type=Path, help="Архив с 11 страницами дивидендов")
    parser.add_argument("--out", type=Path, help="Новый каталог для независимой сборки")
    args = parser.parse_args()
    data = {k: checked(args.base, v) for k, v in PINS["inputs"].items()}
    if args.a20:
        caps = pack_a20(args.a20)
    else:
        caps = (HERE / "limits.csv").read_bytes()
        print("Использован закрепленный срез A20, без исходных таблиц")
    assert digest(caps) == PINS["limits_sha256"]
    nominal, annual = json.loads(data["na20"]), json.loads(data["annual"])
    books = {k: nominal["branches"][k] for k in NAMES}
    if args.raw:
        check_external(args.base, args.raw, annual, nominal)
    else:
        print("Внешние страницы и полный перечень входов М04 отдельно не проверялись")
    dates, a19 = calendar_inputs(data)
    accounts, income = dividends(data, books)
    bound, scenarios = risk(annual, books)
    stats = dict(nominal_dividends=accounts, conditional_risk=bound)
    files = {"limits.csv": caps, "terra_a_2019.csv": a19, "terra_b_2020.csv": income,
             "lots.csv": lots(data, books), "paths.csv": scenarios, "results.json": (json.dumps(stats, indent=2, sort_keys=True)+"\n").encode(),
             **capacity(data, books, dates, caps)}
    if args.out:
        args.out.mkdir(exist_ok=False)
    for name, result in files.items():
        if args.out:
            (args.out / name).write_bytes(result)
        else:
            assert (HERE / name).read_bytes() == result, name
        print(name, digest(result))


if __name__ == "__main__":
    main()
