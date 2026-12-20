"""Два сигнала и два изолированных набора эталонов для приемки кода"""
import argparse
import csv
import hashlib
import io
import json
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FILES = json.loads((HERE / "prefix_inputs.json").read_bytes())["sha256"]
SIGNALS = ("2019-12-31", "2020-01-31")
END = "2020-02-03"
A27 = "research/mop_dynamic_policy/daily_exposure_a27/output/"
N3 = "research/mop_dynamic_policy/markowitz_kkt_n3/results/"


def require(ok, label):
    if not ok:
        raise ValueError(label)


def load(path):
    raw = (ROOT / path).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == FILES[path], path)
    if path.endswith(".json"):
        return json.loads(raw)
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))


def choose(rows, fields):
    return [{k: row[k] for k in fields.split()} for row in rows]


def fixture():
    d = {}
    days = load(A27+"initial.csv") + load(A27+"daily.csv")
    days = sorted((r for r in days if r["date"] <= END), key=lambda r: (r["book"],r["date"]))
    dates = sorted({r["date"] for r in days})
    require(len(dates) == 23 and dates[0] == SIGNALS[0] and dates[-1] == END, "календарь")
    require([(r["book"],r["date"]) for r in days] == [(b,t) for b in "BHM" for t in dates],
            "пропуск даты")
    d["calendar"] = [dict(date=t) for t in dates]
    d["expected_daily"] = choose(days, "book date archive_settled_usd archive_unsettled_usd "
                                 "archive_rights_usd archive_equity_usd archive_nav_usd")
    positions = [r for r in load(A27+"positions.csv") if r["date"] <= END and int(r["quantity"])]
    d["marks"] = choose(positions,"book date security_id mark_usd")
    require(len(positions)==660 and all(r["mark_usd"] for r in positions),"положительные лоты")
    holdings = {(r["book"],r["date"],r["security_id"]):int(r["quantity"]) for r in positions}
    require(len(holdings)==len(positions), "дубль позиции")
    last = dict(zip(dates[1:],dates))
    events = [r for r in load(A27+"cash_events.csv") if r["date"] <= END]
    rights = [r for r in events if r["type"]=="dividend_entitlement"]
    d["rights"] = choose(rights, "model date security_id per_share_usd scheduled_date")
    d["overnight"] = []
    for r in rights:
        key = r["model"], last[r["date"]], r["security_id"]
        require(holdings[key] == int(r["units_before_ex"]),key)
        d["overnight"].append(dict(model=key[0],date=r["date"],security_id=key[2],
                                   previous_close=key[1],held=holdings[key]))
    require(len(rights)==8 and len(events)==13,"права")
    d["expected_events"] = choose(events,"model date security_id type origin amount_usd")
    fills = [r for r in load("research/mop_dynamic_policy/observed_revaluation_a25/output/orders.csv")
             if r["signal"] in SIGNALS]
    require(len(fills)==67 and all(r["execution"] <= END and r["status"]=="full"
            and int(r["archived_fill"]) == int(r["signed_order"]) for r in fills),"исполнения")
    fields = "model signal execution security_id "
    d["archive_orders"] = choose(fills, fields+"held_at_signal signed_order signal_mark_usd order_limit_usd")
    d["archive_fills"] = choose(fills, fields+"archived_fill fill_price_usd")
    d["expected_cost"] = choose(fills, fields+"commission_usd")
    packets = [r for r in load("research/hq_reviews/r20/packets.csv") if r["signal"] in SIGNALS]
    d["balances"] = choose(packets,"model signal nav_usd settled_usd")
    require(len(packets)==6,"состояния")
    lots = [r for r in load("research/hq_reviews/r19/results/sol_1/output/lots.csv")
            if r["signal"] in SIGNALS]
    fields = "model signal security_id "
    d["instruments"] = choose(lots, fields+"held_shares mark_usd")
    d["expected_targets"] = choose(lots, fields+"rule_status target_shares")
    d["expected_orders"] = choose(lots, fields+"control_raw_signed published_control_sent_signed "
                                  "published_control_limit_usd")
    key = lambda r: (r["model"], r["signal"], r["security_id"])
    archived = {key(r): int(r["archive_sent_signed"]) for r in lots if int(r["archive_sent_signed"])}
    require(len(lots)==len({key(r) for r in lots})==106 and len(archived)==67
            and archived=={key(r):int(r["signed_order"]) for r in fills}, "сопоставление")
    kelly = [r for r in load("S09_M4/lots.csv") if r["signal"] in SIGNALS]
    markowitz = [r for r in load(N3+"lots.csv") if r["signal"] in SIGNALS]
    d["kelly_evidence"] = choose(kelly,fields+"classification face margin_min shares_lower "
                                "shares_upper sep_exact_lots sep_binary_lots once_exact_lots once_binary_lots")
    d["markowitz_evidence"] = choose(markowitz,"signal security_id interpolation current_representation "
                                    "status classification face_label hold_slack exact_target_fraction")
    require(len(kelly)==70 and len(markowitz)==144, "сертификаты")
    cert = load(N3+"certificates.json")
    d["m_certificates"] = {s:cert[s] for s in SIGNALS}
    for model in "HB":
        for signal in SIGNALS:
            name = model+"_"+signal
            proof = load("S09_M4/certificates/"+name+".json")
            require(len(proof["cases"])==4 and proof["state"]["day"]==signal, name)
    return d


def encode(data):
    if isinstance(data, dict):
        return ".json", (json.dumps(data,ensure_ascii=False,indent=2)+"\n").encode()
    file = io.StringIO()
    writer = csv.DictWriter(file,list(data[0]),lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
    return ".csv", file.getvalue().encode()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write",action="store_true")
    write = cli.parse_args().write
    dest = HERE / "prefix"
    if write:
        dest.mkdir(exist_ok=True)
    records = []
    for name,data in sorted(fixture().items()):
        suffix,raw = encode(data)
        file = dest/(name+suffix)
        if write:
            file.write_bytes(raw)
        require(file.read_bytes()==raw, name)
        records.append(dict(path=file.name,rows_or_top_keys=len(data),sha256=hashlib.sha256(raw).hexdigest()))
    target = HERE/"prefix_files.csv"
    raw = encode(records)[1]
    if write:
        target.write_bytes(raw)
    require(target.read_bytes()==raw, "хеши")
    print("PASS",len(records),"files",hashlib.sha256(raw).hexdigest())
