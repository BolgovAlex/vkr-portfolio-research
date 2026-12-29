"""Выпуск реестра Sol 3 и проверяемых сравнений на проекциях R88."""

from collections import Counter, defaultdict
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from evidence import GROUPS, number, reconstruct, units_comparison
from settlement import Calendar, InvalidInput, KEY, OUTSIDE, UNKNOWN, require, row_key


BASE = "87e457c4bdab16c382b648de9e16c4ba718dc0ac"
R82 = Path("research/hq_reviews/r82/shared")
R86 = Path("research/hq_reviews/r86/acceptance/output")
R87 = Path("research/hq_reviews/r87")
R88 = Path("research/hq_reviews/r88")
YEARS = ("2019", "2021")


def versions(root):
    manifest = R88 / "sol_3.sha256"
    files = {}
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        path = root / name
        require(path.is_file() and sha256(path.read_bytes()).hexdigest() == digest,
                name, "INPUT_HASH_MISMATCH")
        files[name] = digest
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": files}


def _read(root, name):
    with (root / name).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def index(rows, name):
    result = {}
    for row in rows:
        key = row_key(row)
        require(key not in result, (name, *key), "DUPLICATE_KEY")
        result[key] = row
    return result


def same_keys(first, second, name):
    difference = first.keys() ^ second.keys()
    if difference:
        raise InvalidInput("/".join((name, *min(difference))), "KEY_SET_MISMATCH")


def load(root):
    priority = index(_read(root, R86 / "priority.csv"), "r86/priority")
    joint = index(_read(root, R87 / "acceptance/output/joint.csv"), "r87/joint")
    events = index(_read(root, R87 / "shared/events.csv"), "r87/events")
    links = index((row for row in _read(root, R87 / "shared/links.csv") if row_key(row) in priority),
                  "r87/links")
    coverage = index(_read(root, R88 / "shared/coverage.csv"), "r88/coverage")
    for inputs, label in ((joint, "r87/joint"), (events, "r87/events"), (links, "r87/links"),
                          (coverage, "r88/coverage")):
        same_keys(priority, inputs, label)
    require(len(priority) == 20 and len({(k[0], k[2]) for k in priority}) == 19
            and Counter(key[0] for key in priority) == {"2019": 10, "2021": 10},
            "priority", "UNEXPECTED_START_COUNTS")

    observed_terms = defaultdict(list)
    row_ids = set()
    for row in _read(root, R88 / "shared/terms.csv"):
        key = row_key(row)
        require(key in priority, key, "UNEXPECTED_TERM_KEY")
        require(row["group"] in GROUPS and row["line"].isascii() and row["line"].isdecimal()
                and len(row["row_sha256"]) == 64 and
                all(c in "0123456789abcdef" for c in row["row_sha256"]), key, "INVALID_TERM_PROVENANCE")
        row_id = (row["table"], row["line"])
        require(row_id not in row_ids, key, "DUPLICATE_SOURCE_ROW")
        row_ids.add(row_id)
        observed_terms[key].append(row)
    require(len(row_ids) == 31, "terms", "UNEXPECTED_RELEASE_ROWS")

    calendar_rows = _read(root, R82 / "calendar.csv")
    calendars = {year: Calendar(year, [row for row in calendar_rows if row["year"] == year]) for year in YEARS}
    for key in priority:
        term = observed_terms[key]
        symbol = joint[key]["symbol"]
        require(symbol and all(r["symbol"] == symbol for r in [events[key], links[key], coverage[key], *term]),
                key, "SYMBOL_MISMATCH")
        require(links[key]["status"] == "SIGNAL_ONLY", key, "SIGNAL_LINK_NOT_ADMITTED")
        require(priority[key]["candidate_cents"] == joint[key]["candidate_cents"], key, "PRICE_KEY_MISMATCH")
        amount_rows = sum(r["group"] != "audit" and r["unit_field"] == "USD"
                          and bool(r["amount_usd"]) for r in term)
        lookup = "CANDIDATE" if amount_rows else ("NO_USD_ROW" if term else "ABSENT")
        require((coverage[key]["hits"], coverage[key]["usd_rows"], coverage[key]["lookup"])
                == (str(len(term)), str(amount_rows), lookup), key, "COVERAGE_COUNT_MISMATCH")
    return priority, joint, events, links, dict(observed_terms), calendars


def compute(priority, joint, events, links, observed_terms, calendars):
    ledger, calendars_out, units, traces = [], [], [], []
    for key, old in sorted(priority.items()):
        term_rows = observed_terms[key]
        result = reconstruct(old, term_rows, calendars[key[0]])
        calendar_record = result.pop("calendar")
        row = {
            **result, "symbol": joint[key]["symbol"], "r86_price_status": old["price_status"],
            "r87_cta_pair": int(bool(joint[key]["cta_cents"])),
            "r87_provider_pay_hint": events[key]["provider_pay"],
        }
        ledger.append(row)
        calendar_row = {
            **dict(zip(KEY, key, strict=True)), "symbol": row["symbol"],
            "record": row["record"], "pay": row["pay"], "ex_basis": row["ex_basis"],
            "payment_basis": row["payment_basis"], **calendar_record,
        }
        calendars_out.append(calendar_row)
        comp = units_comparison(row, events[key], links[key], old)
        require((comp["r87_raw_agreement"], comp["r87_scaled_agreement"])
                == (joint[key]["unscaled_check"], joint[key]["scale_check"]), key, "R87_CHECK_MISMATCH")
        units.append({**comp, "symbol": row["symbol"], "r86_price_status": row["r86_price_status"],
                      "r87_cta_pair": row["r87_cta_pair"]})

        doc_counts = Counter(term["source_url"] for term in term_rows if term["source_url"])
        for term in sorted(term_rows, key=lambda row: (row["table"], int(row["line"]))):
            group = term["group"]
            if group == "acceptance":
                role, origin_group = "DATE_OR_TAX_HINT", "REFERENCE_HINT_ONLY"
            elif group == "audit":
                role, origin_group = "AUDIT_OF_SAME_ISSUER_SOURCE", "ISSUER:" + term["symbol"]
            elif group == "issuer" or term["evidence_grade"].startswith("issuer_"):
                role, origin_group = "ISSUER_AMOUNT_EVIDENCE", "ISSUER:" + term["symbol"]
            else:
                role, origin_group = "EXCHANGE_CHECK_AGAINST_R86", "EXCHANGE_SNAPSHOT"
            traces.append({
                **term, "evidence_role": role, "origin_group": origin_group,
                "same_url_rows_at_key": doc_counts[term["source_url"]],
            })
    return ledger, calendars_out, units, traces


def queue_rows(ledger):
    output = []
    for row in ledger:
        missing = row["model_rate_usd"] is None
        if row["status"] == "CONDITIONAL" and row["identity"] == "CUSIP_MATCH":
            continue
        if row["status"] == "STOP":
            witness = "RECONCILED_DATE_CLASS_AND_NOMINAL_SOURCE"
        elif missing and not row["record"]:
            witness = "DATED_COMMON_SHARE_CUSIP_USD_RATE_RECORD_AND_PAY"
        elif missing:
            witness = "DATED_COMMON_SHARE_CUSIP_AND_ISSUER_USD_RATE"
        else:
            witness = "DATED_COMMON_SHARE_CUSIP_FOR_DOCUMENT"
        output.append({
            **{name: row[name] for name in KEY}, "symbol": row["symbol"],
            "status": row["status"], "identity": row["identity"], "minimum_missing_witness": witness,
            "record_hint": row["record"], "pay_hint": row["pay"] or row["r87_provider_pay_hint"],
            "pay_hint_origin": row["payment_basis"] if row["pay"] else (
                "R87_PROVIDER_PROJECTION" if row["r87_provider_pay_hint"] else UNKNOWN
            ),
            "mixed_raw_value_hint": row["hint_raw_values"], "bibliography": row["bibliographic_urls"],
            "lookup_basis": "R88_TERMS_PROJECTION" if row["terms_rows"] else "R87_EVENT_KEY_AND_PROVIDER_PAY",
            "observed_conflicts": row["observed_conflicts"],
        })
    return output


def controlled_probes(calendar):
    key = dict(zip(KEY, ("2021", "2021-09-30", "2021-10-07", "CUSIP.ZZ0000001"), strict=True))
    priority = {**key, "rate_usd": "", "event_status": "", "price_status": UNKNOWN}
    issuer = {
        **key, "symbol": "ZZZ", "group": "issuer", "table": "SYNTHETIC_ISSUER", "line": "1",
        "source_id": key["security_id"], "legal_id": "", "raw_value": "1", "unit_field": "USD",
        "amount_usd": "1", "record": "2021-10-11", "pay": "2021-11-01", "announced": "2021-09-23",
        "source_url": "SYNTHETIC_DOCUMENT", "evidence_grade": "issuer_explicit_dates_and_reconciled_nominal",
        "ex_evidence": "", "usable": "", "amount_basis": "", "source_amount_usd": "", "source_amount_basis": "",
    }
    audit = {**issuer, "group": "audit", "table": "SYNTHETIC_AUDIT", "usable": "True",
             "ex_evidence": "source_explicit", "amount_basis": "nominal_at_record_date",
             "source_amount_usd": "1", "source_amount_basis": "nominal"}
    hint = {**issuer, "group": "acceptance", "unit_field": UNKNOWN, "amount_usd": "",
            "evidence_grade": "Issuer explicit ex-date and payable"}
    cases = (
        ("DIRECT_DATE_MATCHES_T2", priority, [issuer, audit], "CONDITIONAL"),
        ("DIRECT_DATE_CONFLICTS_WITH_T2", priority,
         [{**row, "record": "2021-10-12"} for row in (issuer, audit)], "STOP"),
        ("FULL_CUSIP_CONFLICT", priority, [issuer, {**audit, "legal_id": "CUSIP.ZZ0000002"}], "STOP"),
        ("MIXED_UNIT_WITH_DATES", priority, [hint], UNKNOWN),
        ("R86_NOMINAL_CONFLICT", {**priority, "rate_usd": "1.25",
                                 "event_status": "payment_outside_development", "price_status": "CASH_ONLY"},
         [{**row, "pay": OUTSIDE} for row in (issuer, audit)], UNKNOWN),
    )
    output = []
    for case, base, terms, expected in cases:
        row = reconstruct(base, terms, calendar)
        require(row["status"] == expected, case, "SYNTHETIC_PROBE_FAILED")
        output.append({
            **key, "case": case, "scope": "SYNTHETIC_ONLY", "status": row["status"],
            "model_rate_usd": row["model_rate_usd"], "record": row["record"],
            "first_late_trade": row["first_late_trade"], "ex_basis": row["ex_basis"],
            "calendar_match": row["calendar_match"], "observed_conflicts": row["observed_conflicts"],
            "unresolved": row["unresolved"],
        })
    return output


def _display(value, places=12):
    if not isinstance(value, Fraction):
        return value
    with localcontext() as ctx:
        ctx.prec = max(80, len(str(abs(value.numerator))) + places + 2)
        return f"{Decimal(value.numerator) / Decimal(value.denominator):.{places}f}"


def _human(value, places=6):
    return str(_display(value, places)).replace(".", ",")


def stats(ledger, units):
    eligible = [r for r in ledger if r["model_rate_usd"] is not None]
    fresh = [r for r in eligible if r["r86_rate_usd"] is None]
    comparable = [u for u in units if u["model_rate_usd"] is not None]
    return {
        "n": len(ledger), "nominal": len(eligible), "unresolved_nominal": len(ledger) - len(eligible),
        "nominal_inherited": len(eligible) - len(fresh), "nominal_new": len(fresh),
        "nominal_new_identity": dict(Counter(r["identity"] for r in fresh)),
        "previously_unresolved_keys": sum(r["r86_rate_usd"] is None for r in ledger),
        "conditional_payment_scope": dict(Counter(r["payment_scope"] for r in eligible)),
        "calendar_match": dict(Counter(r["calendar_match"] for r in ledger)),
        "date_basis": dict(Counter(r["ex_basis"] for r in ledger)),
        "rate_status": dict(Counter(r["status"] for r in ledger)),
        "n_independent_comparable": len(comparable),
        "raw_screen": dict(Counter(r["raw_agreement_screen"] for r in units)),
        "scaled_vs_nominal": dict(Counter(r["scaled_vs_model_tolerance"] for r in units)),
        "scaled_r87_rejected_nominal_reference": sum(
            u["r87_scaled_screen_of_nominal_reference"] == "REJECTS_NOMINAL_REFERENCE" for u in units
        ),
        "evidence_rows": sum(r["terms_rows"] for r in ledger),
        "same_source_audit_rows": sum(r["paired_audit_rows"] for r in ledger),
        "basis_counts": dict(Counter(r["amount_basis"] for r in ledger)),
    }


def _price_groups(ledger, units):
    groups = {
        "R86_CONDITIONAL_CLOSE": lambda r: r["r86_price_status"] == "CASH_ONLY",
        "R87_CTA_PAIR": lambda r: r["r87_cta_pair"] == 1,
        "NO_R86_CLOSE_OR_R87_CTA_PAIR": lambda r: r["r86_price_status"] != "CASH_ONLY" and not r["r87_cta_pair"],
    }
    out = {}
    for name, selected in groups.items():
        subset = [r for r in ledger if selected(r)]
        included = {row_key(r) for r in subset}
        out[name] = stats(subset, [r for r in units if row_key(r) in included])
    return out


def _chapter(ledger, times, units, years, groups):
    total = years["ALL"]
    by_day = {(r["date"], r["symbol"]): r for r in times}
    fall_t = by_day["2021-10-07", "T"]
    may_o = by_day["2021-05-28", "O"]
    june_o = by_day["2021-06-30", "O"]
    mdlz = by_day["2021-12-30", "MDLZ"]
    nee = next(r for r in units if r["date"] == "2019-05-31" and r["symbol"] == "NEE")
    oct_t = next(r for r in units if r["date"] == "2021-10-07" and r["symbol"] == "T")
    etr = next(r for r in ledger if r["date"] == "2019-02-13" and r["symbol"] == "ETR")
    accepted = total["raw_screen"]
    text = [
        "## Номинал дивиденда и проверка даты права",
        "",
        f"На {total['n']} приоритетных ключах двух стартов США условный номинал в USD на обыкновенную акцию "
        f"установлен для {total['nominal']}. В эту сумму входят четыре ставки R86 и "
        f"{total['nominal_new']} из {total['previously_unresolved_keys']} оставшихся ключей. "
        "Среди новых ставок три совпали по CUSIP, десять используют датированный символ "
        "и гипотезу о том же классе акции. [Проекция документов](../../../shared/terms.csv) "
        "и [реестр](ledger.csv)",
        "",
        "| Год | Ключей | Условный номинал | Новых из ранее неизвестных | Плановый срок вне года |",
        "|---|---:|---:|---:|---:|",
    ]
    for y in (*YEARS, "ALL"):
        stats_y = years[y]
        title = "Оба года" if y == "ALL" else y
        text.append(
            f"| {title} | {stats_y['n']} | {stats_y['nominal']} "
            f"| {stats_y['nominal_new']} / {stats_y['previously_unresolved_keys']} "
            f"| {stats_y['conditional_payment_scope'].get(OUTSIDE, 0)} |"
        )
    text += [
        "",
        f"Десять пар issuer и audit описывают один документ для каждого события. По O на {may_o['date']} "
        "два документа одного эмитента согласуются на 0,235 USD, даты и CUSIP совпадают. "
        "Обе строки относятся к одному основанию денежной ставки. У MRK на 12.03.2021 и T на 08.04.2021 "
        "даты из указателя сверены отдельно, единица смешанного поля остается UNKNOWN. У O на 30.04.2021 "
        "отсутствуют условия на точный ключ. [Свидетельства](evidence.csv) и [очередь](evidence_queue.csv)",
        "",
        "Пусть $R$ - дата реестра, а $S_2(d)$ - вторая расчетная сессия строго после торговой даты $d$. "
        "Первый поздний день удовлетворяет $S_2(d)>R$, последняя допустимая покупка имеет $S_2(d)\\le R$. "
        "Для 19 известных дат реестра граница T+2 совпала с датой ключа. Простое вычитание одной торговой "
        "сессии совпало в 18 случаях из 19",
        "",
        "| Выпуск и дата ключа | Реестр | Последняя сделка с расчетом в срок и ее T+2 | Первая поздняя и ее T+2 | Предыдущая торговая |",
        "|---|---|---|---|---|",
    ]
    for r in (fall_t, may_o, june_o, mdlz):
        text.append(
            f"| {r['symbol']} {r['date']} | {r['record']} | {r['previous_eligible_trade']} / {r['previous_t2']} "
            f"| {r['first_late_trade']} / {r['late_t2']} | {r['naive_previous_trade']} |"
        )
    text += [
        "",
        "11.10.2021 была торговая сессия без расчета, поэтому вычитание одной сессии из реестра T "
        "дает 08.10 вместо 07.10. У O 31.05.2021 отсутствуют и торговля, и расчет. "
        "Отдельные проверки прямых дат и вывода из реестра сохраняются по кодам. Все прямые даты "
        "в проекции согласуются с T+2. При искусственном конфликте сохраняются заявленная дата и STOP. "
        "Для MDLZ известно превышение границы реестра, точная "
        "вторая расчетная сессия лежит вне сетки. [Календарные границы](calendar.csv) и [пробы](probes.csv)",
        "",
        f"До пересчета две суммы R87 согласуются в допуске для 19 из 20 ключей. "
        f"Принятие независимой ставки на этом основании дало бы {accepted['ACCEPTS_NONNOMINAL']} "
        f"ошибок на известных номиналах и четыре совпадения. Еще три случая остаются без контрольного "
        "номинала. По WMT этот фильтр отверг бы правильную независимую ставку 0,55 USD. "
        "При сравнении суммы поставщика после масштаба с найденным номиналом 16 из 17 укладываются "
        f"в допуск. Исключение - T на {oct_t['date']}, {_human(oct_t['provider_scaled_rate_usd'])} "
        "против 0,52 USD на акцию. [Сравнение единиц](units.csv)",
        "",
        f"На {nee['date']} NEE исходная скорректированная ставка 0,3125 USD дает "
        f"{_human(nee['independent_right_100_usd'], 2)} USD условного права на 100 акций. Номинал из "
        f"отчетности дает {_human(nee['model_right_100_usd'], 2)} USD, разница 93,75 USD или 75% "
        f"номинального права. При фиксированной цене 198,21 USD и исходной 198,94 USD изменение "
        f"с правом меняет знак с {_human(nee['candidate_plus_secondary_right_100_change_usd'], 2)} "
        f"на +{_human(nee['candidate_plus_model_right_100_change_usd'], 2)} USD. У ETR на {etr['date']} "
        "валовая сумма 0,91 USD на акцию установлена по номинальному основанию. Отметка о недивидендном "
        "распределении относится к налоговой природе суммы",
        "",
        f"Номинал есть на {groups['R87_CTA_PAIR']['nominal']} из {groups['R87_CTA_PAIR']['n']} ключей с парой CTA, "
        f"на {groups['R86_CONDITIONAL_CLOSE']['nominal']} из {groups['R86_CONDITIONAL_CLOSE']['n']} "
        "ключей с условной ценой R86 и на "
        f"{groups['NO_R86_CLOSE_OR_R87_CTA_PAIR']['nominal']} из "
        f"{groups['NO_R86_CLOSE_OR_R87_CTA_PAIR']['n']} остальных. Фактическое удержание, погашение, "
        "налоговая проводка, зачисление, расходуемость и доступность исходной версии на сигнале "
        "остаются UNKNOWN",
    ]
    return "\n".join(text) + "\n"


def _write_csv(target, filename, rows, key=row_key):
    rows = sorted(rows, key=key)
    with (target / filename).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: _display(value) for name, value in row.items()})


def _write_json(target, name, report):
    (target / name).write_text(json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False,
                                         indent=2) + "\n", encoding="utf-8")


def run(root, target):
    inputs = versions(root)
    loaded = load(root)
    ledger, times, units, trace = compute(*loaded)
    probes = controlled_probes(loaded[-1]["2021"])
    results = {year: stats([r for r in ledger if year == "ALL" or year == r["year"]],
                           [r for r in units if year == "ALL" or year == r["year"]]) for year in (*YEARS, "ALL")}
    prices = _price_groups(ledger, units)
    require(sum(s["n"] for s in prices.values()) == len(ledger), "price_groups", "PRICE_PARTITION_MISMATCH")
    text = _chapter(ledger, times, units, results, prices)
    queue = queue_rows(ledger)
    target.mkdir()
    _write_csv(target, "ledger.csv", ledger)
    _write_csv(target, "calendar.csv", times)
    _write_csv(target, "units.csv", units)
    _write_csv(target, "evidence.csv", trace, lambda r: (*row_key(r), r["table"], int(r["line"])))
    _write_csv(target, "evidence_queue.csv", queue)
    _write_csv(target, "probes.csv", probes, lambda row: (*row_key(row), row["case"]))
    _write_json(target, "summary.json", {
        "status": "OK", "base_commit": BASE, "scope": "STATIC_US_CONDITIONAL_DIVIDEND_TERMS",
        "results": results, "price_groups": prices, "queue_rows": len(queue),
        "price_groups_by_year": {
            y: _price_groups([r for r in ledger if r["year"] == y],
                             [r for r in units if r["year"] == y]) for y in YEARS
        },
        "synthetic_probe_status": dict(Counter(row["status"] for row in probes)),
        "distinct_bibliographic_urls": len({r["source_url"] for r in trace if r["source_url"]}),
        "naive_calendar_mismatches": [dict(zip(KEY, row_key(r), strict=True)) for r in times
                                      if r["naive_match"] == "CONFLICT"],
        "actual_payment_date": UNKNOWN, "actual_cash_availability": UNKNOWN,
    })
    _write_json(target, "input_versions.json", inputs)
    (target / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    target = Path(sys.argv[2])
    try:
        run(Path(sys.argv[1]), target)
    except InvalidInput as exc:
        target.mkdir()
        _write_json(target, "summary.json", {"status": "STOP", "base_commit": BASE, "issues": [exc.issue]})
        raise SystemExit(str(exc)) from None
