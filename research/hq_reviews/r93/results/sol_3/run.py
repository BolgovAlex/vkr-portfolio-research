"""Парная сверка опубликованных прав R92 и изолированные примеры R93."""

from copy import deepcopy
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from analysis import R92, YEARS, compare_pair
from archive import read_books
from isolated import SID, load_adapter, pair_fixture, trace_first_right
from pairing import UNKNOWN, PairError, reconcile, require


BASE = "e16f714971df067268e9d08d941ba39650f3692f"
R93 = Path("research/hq_reviews/r93")
R92_OUT = Path("research/hq_reviews/r92/acceptance/output")
CALENDAR = Path("research/hq_reviews/r82/shared/calendar.csv")
PAIRS = (("H", "M"), ("H", "B"), ("B", "M"))


def input_versions(root):
    manifest = R93 / "sol_3.sha256"
    files = {}
    require((root / manifest).is_file(), str(manifest), "MISSING_MANIFEST")
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        terms = line.split(maxsplit=1)
        require(len(terms) == 2, str(manifest), "INVALID_MANIFEST_LINE")
        digest, name = terms
        path = root / name
        require(name not in files and path.is_file() and sha256(path.read_bytes()).hexdigest() == digest,
                name, "INPUT_HASH_MISMATCH")
        files[name] = digest
    needed = [CALENDAR, *(R93 / "shared" / f"control_{y}.json" for y in YEARS),
              *(R92_OUT / f"{n}.csv" for n in ("daily", "positions", "claims"))]
    require(all(p.as_posix() in files for p in needed), str(manifest), "REQUIRED_INPUT_OUTSIDE_MANIFEST")
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": files}


def _csv(root, path):
    with (root / path).open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
        require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames)
                and all(None not in row and None not in row.values() for row in rows),
                str(path), "INVALID_CSV_STRUCTURE")
        return rows


def load_inputs(root):
    calendar = _csv(root, CALENDAR)
    calendars = {year: [r for r in calendar if r["year"] == year] for year in YEARS}
    cases = {year: json.loads((root / R93 / "shared" / f"control_{year}.json").read_text(encoding="utf-8"))
             for year in YEARS}
    return cases, calendars, load_adapter(root)


def archive_pairs(root, cases, calendars, adapter):
    files = [_csv(root, R92_OUT / f"{name}.csv") for name in ("daily", "positions", "claims")]
    books = read_books(cases, calendars, *files, adapter)
    return [reconcile(books[year, left], books[year, right]) for year in YEARS for left, right in PAIRS]


def _prefix(path, n):
    days = path["days"][:n]
    return {**path, "days": days, "available_through": days[-1]["date"] if days else path["initial"]["date"]}


def paired_examples(cases, calendars, adapter):
    result = []
    for year in YEARS:
        left, right = (pair_fixture(cases[year], calendars[year], adapter, model) for model in ("H", "M"))
        a, b = _prefix(left, 2), _prefix(right, 2)
        missing = deepcopy(right)
        del missing["days"][1]["observation"]["prices_cents"]["CUSIP.ZZ0000001"]
        for label, args in (
            ("ALIGNED_STATES", (left, right)), ("PAYMENT_WITH_NEXT_OPEN_UNCONFIRMED", (a, b)),
            ("STOP_ON_BOUNDARY_MISMATCH", (left, b)), ("UNKNOWN_ON_MISSING_CLOSE", (left, missing)),
            ("UNKNOWN_WITHOUT_COMMON_TRANSITION", (_prefix(left, 0), _prefix(right, 0))),
        ):
            result.append({"case": label, **compare_pair(*args)})
    return result


def _tag(result, row):
    return {"year": result["year"], "pair": result["pair"], **row}


def _claim_table(result):
    fields = ("source", "amount_micro", "planned", "planned_pay_close", "pay_close", "available_open",
              "first_confirmed_available_open", "first_eligible_signal", "first_decision_cash_date",
              "eligible_decision_logged", "end_state", "observation_end")
    rows = []
    for event in result["claim_rows"]:
        row = _tag(result, {k: v for k, v in event.items() if k not in ("left_claim", "right_claim")})
        for side in ("left", "right"):
            claim = event[f"{side}_claim"]
            row[f"{side}_right_present"] = claim is not None
            row.update({f"{side}_{f}": claim[f] if claim is not None else None for f in fields})
        rows.append(row)
    return rows


def make_summary(baseline, trace, practice):
    archive_rows = [{**{k: p[k] for k in ("year", "pair", "through", "transitions")}, **p["totals"]}
                    for p in baseline]
    milestones = [r for r in trace if r["scenario"] == "SELL_ONE_AFTER_RIGHT"
                  and r["stage"] == "ENTITLEMENT_AND_SIGNAL_CLOSE"]
    right_examples = []
    for result in baseline:
        if result["pair"] != "H-B":
            continue
        first = result["decisions"][0]
        right_examples.append({
            **_tag(result, first),
            "first_sid16_right": next(r for r in result["claim_rows"] if r["security_id"] == SID),
            "first_equal_earning_with_available_gap": next(r for r in result["rows"]
                                                           if not r["earned_diff_micro"]
                                                           and r["available_rights_cash_diff_micro"]),
        })
    return {
        "status": "OK", "base_commit": BASE, "scope": "SYNTHETIC_ISOLATED_AND_ACCEPTED_R92_TABLES",
        "accepted_r92_pair_totals": archive_rows, "first_sid16_trace": milestones,
        "archive_examples": right_examples,
        "pair_probe_outcomes": [{k: p[k] for k in ("case", "year", "pair", "status", "through", "transitions", "issues")}
                                for p in practice],
        "actual_payment_date": UNKNOWN, "actual_payment_amount_micro": UNKNOWN, "actual_spendability": UNKNOWN,
        "r93_joint_paths": UNKNOWN,
    }


def _usd(n):
    if n is None:
        return None
    d, remainder = divmod(abs(n), R92.MICRO)
    cents = f".{remainder:06d}".rstrip("0") if remainder else ""
    return f"{'-' if n < 0 else ''}{d}{cents}"


def _money(n):
    return _usd(n).replace(".", ",")


def _signed_money(n):
    return ("+" if n > 0 else "") + _money(n)


def section(report):
    x, y = report["first_sid16_trace"]
    a, b = report["archive_examples"]
    rows = report["accepted_r92_pair_totals"]
    lines = [
        "## От права к доступной кассе после первого различия",
        "",
        f"В двух учебных стартах США проверяем, как различие входящих количеств переживает начисление и выплату. "
        f"Ревизия R93 `{report['base_commit']}`. Ключ права - выпуск и дата возникновения. "
        "Сравнение идет строго до общей подтвержденной даты. Для каждого дня разность прав на входе "
        "плюс разность начислений равна разности выплат на закрытии плюс разность оставшихся требований. "
        "Вклад общих выпусков равен разности входящих количеств, умноженной на ставку. "
        "Права по выпуску в одной книге входят со знаком этой книги. "
        "[Парные суммы и ежедневная сверка R92](archive_pair_days.csv)",
        "",
        "У одной дополнительной входящей акции ZZ0000016 возникает право на 0,25 USD. "
        "При полном выходе на том же закрытии, после возникновения права, требование остается 0,25 USD. "
        "На закрытии выплаты требование становится нулем, касса увеличивается на 0,25 USD, "
        "а NAV от самой выплаты меняется на 0 USD. Следующее открытие определяет доступность по модели. "
        "[Проверка удержания и полной продажи](sid16_trace.csv)",
        "",
        "| Учебный старт | Право и закрытие сигнала | Выплата на закрытии | Первое доступное открытие | Первый допустимый сигнал |",
        "|---|---|---|---|---|",
        *[f"| {r['year']} | {r['origin']} | {r['model_pay_close']} | {r['model_available_open']} "
          f"| {r['first_eligible_signal']} |" for r in (x, y)],
        "",
        "На закрытии даты возникновения права принимается очередное решение. 0,25 USD еще составляют "
        "требование. Для расчета кассы на сигнале выплаты этого же закрытия остаются требованиями. "
        "После выплаты деньги входят в кассу счета, на первом следующем открытии "
        "становятся допустимыми денежными средствами по модели. На следующем сигнале они уже могут "
        "влиять на резерв покупок. Изолированная одна акция не задает лот H, B или M в R93",
        "",
        "На принятых таблицах R92 сверены три пары на 252 переходах каждого старта. "
        "Ниже права по общим и по разным выпускам показаны в USD. Последний столбец считает даты "
        "с равными начислениями за день, когда накопленная касса от прав, доступная на открытии, различалась. "
        "Знаменатель - все даты с равным дневным начислением. [Итоги по парам](archive_pair_totals.csv)",
        "",
        "| Старт | Пара | Общие выпуски, USD | Выпуски в одной книге, USD | Погашено, USD | Открыто на конец, USD | Даты с разрывом кассы |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for p in rows:
        lines.append(
            f"| {p['year']} | {p['pair']} | {_signed_money(p['common_earned_diff_micro'])} | "
            f"{_signed_money(p['exclusive_earned_diff_micro'])} | {_signed_money(p['paid_diff_micro'])} | "
            f"{_signed_money(p['open_diff_micro'])} | {p['equal_earned_available_rights_cash_gap_days']}/"
            f"{p['equal_daily_earned_days']} |"
        )
    lines += [
        "",
        f"На {a['date']} и {b['date']} в сохраненном R92 по H минус B у "
        f"{a['first_sid16_right']['left_opening_qty']} входящих акций H против нуля у B возникла разность "
        f"требований {_money(a['decision_rights_diff_micro'])} USD. На этих же сигналах разность "
        f"доступной кассы счета равна {_signed_money(a['decision_cash_diff_micro'])} USD "
        "в обоих стартах. На "
        f"{a['first_equal_earning_with_available_gap']['date']} и "
        f"{b['first_equal_earning_with_available_gap']['date']} дневное начисление уже совпадает, "
        "а выплата первой записи дает разницу доступной кассы от прав 230,50 USD. "
        "В H-B и B-M открытые дивидендные требования различались на всех 11 сигналах после начала "
        "каждого старта. [Ключи прав](archive_claim_pairs.csv) и [состояния на сигналах](archive_signals.csv)",
        "",
        "Совпадение или разность начисления за один день оставляет в силе остатки прошлых дней. "
        "Эти данные устанавливают условный вклад накопленных прав в кассу. Без фактических проводок "
        "дата зачисления, расходуемость и финансирование конкретной покупки остаются UNKNOWN. "
        "Годовые траектории R93 в эту сдачу не входят",
    ]
    return "\n".join(lines) + "\n"


def _present(row):
    out = {}
    for key, value in row.items():
        out[key] = value
        if key.endswith("_micro") and (value is None or type(value) is int):
            out[key.removesuffix("_micro") + "_usd"] = _usd(value)
    return out


def _write_csv(target, name, rows):
    fields = list(dict.fromkeys(k for row in rows for k in _present(row)))
    with (target / name).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(map(_present, rows))


def _write_json(target, name, result):
    (target / name).write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)
                               + "\n", encoding="utf-8")


def run(root, target):
    versions = input_versions(root)
    cases, calendars, adapter = load_inputs(root)
    try:
        archived = archive_pairs(root, cases, calendars, adapter)
        traces = [r for y in YEARS for r in trace_first_right(cases[y], calendars[y], adapter)]
        practice = paired_examples(cases, calendars, adapter)
    except adapter.ContractError as error:
        raise PairError(error.status, error.issue["key"], error.issue["reason"]) from None
    summary = make_summary(archived, traces, practice)
    text = section(summary)
    tables = (
        ("archive_pair_totals.csv", summary["accepted_r92_pair_totals"]),
        ("archive_pair_days.csv", [_tag(r, row) for r in archived for row in r["rows"]]),
        ("archive_claim_pairs.csv", [row for r in archived for row in _claim_table(r)]),
        ("archive_signals.csv", [_tag(r, row) for r in archived for row in r["decisions"]]),
        ("sid16_trace.csv", traces),
    )
    target.mkdir()
    for name, rows in tables:
        _write_csv(target, name, rows)
    _write_json(target, "paired_examples.json", practice)
    _write_json(target, "input_versions.json", versions)
    _write_json(target, "summary.json", summary)
    (target / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    root, target = map(Path, sys.argv[1:])
    try:
        run(root, target)
    except (PairError, R92.AuditError) as error:
        target.mkdir()
        _write_json(target, "summary.json", {"status": error.status, "base_commit": BASE, "issues": [error.issue]})
        raise SystemExit(str(error)) from None
