"""Офлайн-проверка R123 на архивных начислениях и изолированных копиях"""

import csv
import hashlib
import importlib.util
import json
import sys
from fractions import Fraction
from pathlib import Path

BASE = "75148d3f15b80cf04ebf7375c13c5d35356c67da"
FOLDER = "research/hq_reviews/r123"
MANIFEST = "59bf90cece6c3c0f7b5a32917502d259a0fb0add39277e2951b6e89322041658"

SPEC = importlib.util.spec_from_file_location("astra", Path(__file__).with_name("api.py"))
if not SPEC or not SPEC.loader:
    raise ImportError("api")
api = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(api)
U = api.UNKNOWN


def inputs(root):
    manifest = (root / FOLDER / "astra.sha256").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("astra.sha256")
    hashes = {path: h for h, path in (line.split() for line in manifest.decode().splitlines())}

    def read(name):
        path = f"{FOLDER}/shared/{name}.csv"
        data = (root / path).read_bytes()
        if hashlib.sha256(data).hexdigest() != hashes[path]:
            raise ValueError(path)
        return list(csv.DictReader(data.decode().splitlines()))

    return read("cases"), read("claims")


def key(row):
    return row["issue"], row["date"]


def amount(claim):
    prior = claim["prior"]
    if not prior.isascii() or not prior.isdecimal() or int(prior) <= 0:
        raise ValueError(f"claims.prior: {prior}")
    rate = api.rate(claim["rate"], "claims")
    return U if rate is None else str(int(prior) * rate)


def apply(claims, resolved):
    """После проверки свидетельств применить результат к входящим остаткам"""
    events = {key(r): r for r in resolved}
    if len(events) != len(resolved):
        raise ValueError("resolved: duplicate")
    seen = set()
    result = []
    for original in claims:
        identity = (original["year"], original["model"], *key(original))
        if identity in seen or original["year"] != original["date"][:4]:
            raise ValueError(f"claims: {identity}")
        seen.add(identity)
        if api.rate(original["amount"], "claims.amount") != api.rate(amount(original), "claims"):
            raise ValueError(f"claims: inconsistent amount {identity}")
        row = dict(original)
        terms = events.get(key(original))
        if terms:
            for field in ("rate", "due"):
                if row[field] == U and terms[field] != U:
                    row[field] = terms[field]
                    row["corrected"] = "1"
            if row["rate"] != original["rate"]:
                row["amount"] = amount(row)
        result.append(row)
    return result


def compare(before, after, resolutions, scope, scenario):
    """Сумма вновь определенных прав отдельно от разности известных сумм"""
    changes = {key(r): r for r in resolutions}
    effects = []
    for old, new in zip(before, after, strict=True):
        if key(old) not in changes:
            if old != new:
                raise ValueError("claims: changed outside queue")
            continue
        terms = changes[key(old)]
        was, now = old["amount"], new["amount"]
        change = U if U in (was, now) else str(Fraction(now) - Fraction(was))
        added = now if was == U and now != U else "0"
        if new["due"] == U:
            plan = U
        elif new["due"] == "AFTER_WINDOW" or new["due"][:4] > new["year"]:
            plan = "AFTER_WINDOW"
        else:
            plan = "IN_WINDOW"
        effects.append(dict(scope=scope, scenario=scenario, year=new["year"], model=new["model"],
                            issue=new["issue"], date=new["date"], prior=new["prior"],
                            old_rate=old["rate"], new_rate=new["rate"], old_due=old["due"],
                            new_due=new["due"], old_amount=was, new_amount=now,
                            newly_known_usd=added, amount_difference_usd=change, planned=plan,
                            match=terms["match"], reason=terms["reason"]))
    return effects


def training(case, link="EX"):
    """Реквизиты учебной копии существуют только в памяти"""
    if case["assignment"] != "control" or key(case) not in api.CONTROLS:
        raise ValueError("cases: control only")
    ref = f'control-{case["issue"]}-{case["date"]}'
    evidence = dict(issue=case["issue"], date=case["date"], anchor=case["anchor"],
                    issuer="CONTROL_ONLY " + case["symbol"], security_class="COMMON",
                    unit="USD_PER_COMMON_THEN", match=link, ex=case["date"] if link == "EX" else U,
                    record=U, rate=case["rate"], due=case["due"], refs=ref, scope="RETROSPECTIVE")
    local = dict(ref=ref, url=f'urn:r123:control:{case["issue"]}:{case["date"]}',
                 document_date=case["date"], locator="CONTROL_ONLY cases.csv",
                 fact="CONTROL_ONLY " + case["symbol"], sha256=U)
    return evidence, local


def controls(cases, claims):
    originals = [c for c in cases if c["assignment"] == "control"]
    holders = [c for c in claims if key(c) in api.CONTROLS]
    scenarios = [
        # Название, стертые поля, вид проверки, предоставленные поля
        ("RATE", ("rate",), "EX", ("rate",)),
        ("DUE", ("due",), "EX", ("due",)),
        ("BOTH", ("rate", "due"), "EX", ("rate", "due")),
        ("BOTH_PAY", ("rate", "due"), "PAY", ("rate", "due")),
        ("ONLY_RATE", ("rate", "due"), "EX", ("rate",)),
        ("ONLY_DUE", ("rate", "due"), "EX", ("due",)),
        ("NO_FACTS", ("rate", "due"), U, ()),
    ]
    effects = []
    for name, erase, link, available in scenarios:
        mask = dict.fromkeys(erase, U)
        masked = [dict(c, **mask) for c in originals]
        old = [dict(row, **mask, amount=U if "rate" in erase else row["amount"], corrected="0")
               for row in holders]
        findings, sources = [], []
        if link != U:
            for case in originals:
                finding, source = training(case, link)
                for field in ("rate", "due"):
                    if field not in available:
                        finding[field] = U
                findings.append(finding)
                sources.append(source)
        resolved = api.resolve(masked, findings, sources)
        new = apply(old, resolved)
        effects.extend(compare(old, new, resolved, "CONTROL_ONLY", name))
    return effects


def rejections(cases):
    """Отрицательные проверки на копиях, без добавления документов"""
    indexed = {key(c): c for c in cases}
    example = indexed["137", "2019-02-13"]
    evidence, source = training(example)
    masked = dict(example, rate=U, due=U)
    audit = []

    def reject(scenario, case, finding, reason):
        isolated = [case if key(c) == key(case) else c for c in cases]
        rows = api.resolve(isolated, [finding], [source])
        row = next(r for r in rows if key(r) == key(case))
        if row["reason"] != reason or any(row[k] != U for k in ("rate", "due", "match", "refs")):
            raise ValueError(f"Unexpected acceptance: {scenario}")
        audit.append(dict(scope="NEGATIVE_CONTROL_ONLY", scenario=scenario, **row))

    reject("WRONG_CLASS", masked, dict(evidence, security_class="PREFERRED"), "CLASS")
    reject("EX_WRONG_DAY", masked, dict(evidence, ex=example["signal"]), "EX_CONFLICT")
    may = indexed["319", "2021-05-28"]
    april = indexed["319", "2021-04-30"]
    outside = indexed["107", "2019-12-13"]
    for name, case, due in (("ADJACENT_MONTH", april, may["pay_hint"]),
                            ("OUTSIDE_LITERAL", outside, "OUTSIDE"),
                            ("OUTSIDE_AS_DATE", outside, indexed["107", "2019-09-13"]["pay_hint"])):
        bad = dict(evidence, issue=case["issue"], date=case["date"], anchor=case["anchor"],
                   issuer="Учебная подмена срока", rate=U, due=due, match="PAY", ex=U, refs=U)
        reject(name, case, bad, "PAY_NO_EXACT_DAY")
    return audit


def allocation(claims, effects):
    """Проверка результата по известному контрольному дню после вызова resolve"""
    rows = []
    for e in effects:
        prefix = [c for c in claims if c["year"] == e["year"] and c["model"] == e["model"]
                  and c["date"] <= e["date"]]
        target = next(c for c in prefix if key(c) == key(e))
        benchmark = target["due"]
        other = [c for c in prefix if key(c) != key(e) and c["due"] == benchmark]
        known_other = sum((Fraction(c["amount"]) for c in other if c["amount"] != U), Fraction())
        result = dict(scope=e["scope"], scenario=e["scenario"], year=e["year"], model=e["model"],
                      issue=e["issue"], date=e["date"], reference_due=benchmark,
                      other_issues="|".join(c["issue"] for c in other), other_known_usd=str(known_other))
        for phase in ("old", "new"):
            when, value = e[phase + "_due"], e[phase + "_amount"]
            dated = known_other
            if when == benchmark and value != U:
                dated += Fraction(value)
            complete = not any(c["amount"] == U for c in other) and not any(
                c["due"] == U for c in prefix if key(c) != key(e))
            if when == U or (when == benchmark and value == U):
                complete = False
            result[phase + "_known_dated_usd"] = str(dated)
            result[phase + "_full_dated_usd"] = str(dated) if complete else U
        result["cash_receipt"] = U
        rows.append(result)
    return rows


def calculate(cases, claims):
    queue = [c for c in cases if c["assignment"] != "control"]
    resolved = api.resolve(queue, [], [])
    archive = apply(claims, resolved)
    if archive != claims:
        raise ValueError("claims: changed without evidence")
    current = compare(claims, archive, resolved, "ARCHIVE", "NO_NEW_FACTS")
    simulations = controls(cases, claims)
    return dict(resolved=resolved, archive_effect=current, control_effect=simulations,
                control_due=allocation(claims, simulations), rejected=rejections(cases))


def summary(tables, claims):
    active = tables["archive_effect"]
    controls_only = [r for r in tables["control_effect"] if r["scenario"] == "ONLY_RATE"]
    return dict(base=BASE, manifest_sha256=MANIFEST, role="astra", currency="USD",
                real=dict(scope="NO_NEW_FACTS", cases=len(tables["resolved"]), positions=len(active),
                          claims_checked=len(claims), rows_modified=0, new_sources=0,
                          amounts_unknown=sum(r["amount"] == U for r in claims),
                          target_unknown=sum(r["new_amount"] == U for r in active),
                          status=U, paid=U, cash_credit="STOP", trading="STOP"),
                example=dict(scope="CONTROL_ONLY", description="Копии известных записей с удаленными полями",
                             restored_without_due=[{k: r[k] for k in (
                                 "year", "model", "issue", "date", "prior", "new_rate", "new_amount", "new_due")}
                                 for r in controls_only]),
                negative={row["scenario"]: row["reason"] for row in tables["rejected"]},
                rows={name: len(records) for name, records in tables.items()})


def usd(value):
    """В контрольных строках денежные суммы конечны в десятичной записи"""
    if value == U:
        return U
    x = Fraction(value)
    units, remainder = divmod(x.numerator, x.denominator)
    decimals = ""
    while remainder and len(decimals) < 12:
        digit, remainder = divmod(10 * remainder, x.denominator)
        decimals += str(digit)
    return str(x) if remainder else f"{units}," + decimals.ljust(2, "0")


def section(tables, report):
    def day(text):
        return ".".join(reversed(text.split("-")))

    def holder(records, issue, model, scenario):
        return next(r for r in records if r["issue"] == issue and r["model"] == model
                    and r["scenario"] == scenario)

    example = tables["control_effect"]
    schedule = tables["control_due"]
    amounts = [e for e in example if e["scenario"] == "BOTH"]
    full = holder(schedule, "3", "M", "BOTH")
    partial = holder(schedule, "3", "M", "ONLY_RATE")
    t = holder(example, "3", "M", "BOTH")
    etr = holder(schedule, "137", "B", "BOTH")
    live = report["real"]
    lines = [
        "## Что меняет восстановление ставки и срока дивиденда",
        "",
        "На исторических позициях США ставку и срок нужно проверять отдельно. "
        "Сумма требования равна числу обыкновенных акций у держателя до торгов в день события, "
        "умноженному на ставку в долларах на акцию в единице того дня. Срок определяет, к какому "
        "дню относится плановая выплата. Без подтверждения погашения программа не зачисляет деньги",
        "",
        "Поправка относится к паре выпуска и даты, с проверкой эмитента, обыкновенного класса "
        "и единицы. В режиме EX требуется прямо указанная дата события. В режиме PAY прежняя "
        "подсказка о дне выплаты должна однозначно связать событие с датой из документа по той же "
        "бумаге. Такая связь условна и ничего не доказывает о биржевой дате отсечения. "
        "Без документа подсказка сама по себе не заполняет срок",
        "",
        "### Изолированная проверка на ранее известных условиях",
        "",
        "В копиях записей ETR и T поочередно скрыты ставка, срок и оба поля. Восстановление "
        "по учебным свидетельствам дает следующие требования по исходным количествам. "
        "В таблице показаны только книги с данным начислением. H, B и M ведутся раздельно",
        "",
        "| Событие | Выпуск | Книга | Акций до торгов | Ставка, USD | Право, USD | Плановый срок |",
        "| --- | --- | --- | ---: | ---: | ---: | --- |",
    ]
    for row in amounts:
        name = "ETR" if row["issue"] == "137" else "T"
        lines.append(f'| {day(row["date"])} | {name} ({row["issue"]}) | {row["model"]} | {row["prior"]} '
                     f'| {usd(row["new_rate"])} | {usd(row["new_amount"])} | {day(row["new_due"])} |')
    lines.extend([
        "",
        "Если восстановить только ставку при двух пропусках, суммы в таблице уже определены, "
        "а срок каждого требования остается неизвестным. Если восстановить только срок, "
        "полная сумма слагаемых на эту дату неизвестна. При изначально известной ставке "
        "уточнение одного срока меняет распределение по датам и сохраняет номинал. "
        "Увеличение известной части при заполнении ставки не означает прироста капитала. "
        "Разность с неизвестным номиналом вычислить нельзя",
        "",
        "### Два требования с одним плановым днем",
        "",
        f'У M на {day(t["date"])} есть еще выпуск {full["other_issues"]} с тем же сроком '
        f'{day(full["reference_due"])}. Если у T скрыты оба поля, на эту дату удается отнести '
        f'{usd(full["old_known_dated_usd"])} USD по другой бумаге. После восстановления одной ставки '
        f'сумма права T известна и равна {usd(t["new_amount"])} USD, но к выбранной дате '
        f'по-прежнему привязано только {usd(partial["new_known_dated_usd"])} USD. '
        f'Когда подтвержден также срок T, сумма двух требований на этот день составляет '
        f'{usd(full["new_full_dated_usd"])} USD. Совпадение дат у двух выпусков не дает основания '
        'переносить условия одного на другой',
        "",
        f'В книге B на {day(etr["reference_due"])} к ранее известным '
        f'{usd(etr["other_known_usd"])} USD по выпуску {etr["other_issues"]} добавляется '
        f'установленное право ETR. Получается {usd(etr["new_full_dated_usd"])} USD. '
        'В обоих примерах взяты требования своей книги только по день контрольного события '
        'включительно. Плановая сумма не подтверждает зачисление или право расходовать деньги',
        "",
        "### Граница применения",
        "",
        f'Без новых свидетельств все {live["claims_checked"]} строки начислений сохранились. '
        f'В рабочей очереди остаются {live["target_unknown"]} позиций по девяти событиям '
        'с неизвестной ставкой и сроком. Еще три строки T от 08.10.2020 вне очереди. '
        'Учебные свидетельства не попали в архив. Контроль не подтверждает фактическую '
        'выплату, непрерывную принадлежность выпуска историческому эмитенту или доступность '
        'ретроспективных сведений на дату выбора акций. Повторного прибавления прав к NAV нет',
        "",
    ])
    return "\n".join(lines)


def main(root, output):
    cases, claims = inputs(root)
    tables = calculate(cases, claims)
    report = summary(tables, claims)
    output.mkdir(parents=True, exist_ok=True)
    for name, records in tables.items():
        with (output / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=records[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    (output / "summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(tables, report), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
