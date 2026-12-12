"""Проверки штаба для S48-R2. Только синтетика, без рыночных исходов.

Запускать отдельным файлом с PYTHONPATH на корень проверяемой версии.
--baseline нужен только для воспроизведения ранее принятого кода R1.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from research.completion.s48_admission import synthetic as s
from research.completion.s48_admission.confirmations import load_confirmations
from research.completion.s48_admission.engine import Evidence, summarize_window

CASES = (
    "positive",
    "documented_carry",
    "filled_after_close",
    "intraday_only",
    "conflicting_close",
    "right_denied_but_paid",
    "unverified_status_continuity",
    "carry_before_decision",
    "fund_as_master",
)
GOOD = set(CASES[:2])


def check(ok, *detail):
    if not ok:
        raise AssertionError(detail)


def import_json(data, target, windows, fund=False):
    # Перестраиваем связанный экспорт после изменения фактов, чтобы ловить
    # содержательные противоречия и при верных хешах первичных файлов.
    s.bind_primary(data)
    records = data.pop("primary_records")
    if fund:
        for record in records:
            record["source"] = "IWB-fund-holdings-only"
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)

        def write(path, obj):
            raw = json.dumps(obj, sort_keys=True).encode()
            path.write_bytes(raw)
            return sha256(raw).hexdigest()

        filename = "primary.json"
        data["primary_sources"] = [
            {"file": filename, "sha256": write(folder / filename, records)}
        ]
        path = folder / "confirmations.json"
        load_confirmations(path, write(path, data), target, windows)


def install_carry(data, valid):
    order = s.order(
        s.DEFERRED_ORDER, s.TARGET, s.TERMINAL, "sell", "2026-02-03", "2026-02-04"
    )
    order.update(
        origin_session="2026-01-29",
        deferred_ref=s.reference("policy-deferred", s.DEFERRED_ORDER),
        deferred_at="2026-01-29T16:01:00-05:00",
    )
    if valid:
        order.update(
            decision_at="2026-01-29T15:40:00-05:00",
            registered_at="2026-01-29T15:50:00-05:00",
        )
    data["orders"].append(order)
    data["order_plans"].append(s.plan(s.TARGET, s.TERMINAL, s.DEFERRED_ORDER))
    data["markets"].append(s.market(s.NEXT_SIGNAL, s.TARGET, s.TERMINAL))


def get_results(windows, target):
    return [summarize_window(w, target, width=200)[1] for w in windows]


def prepare(case):
    data = s.fixture()
    if case == "fund_as_master":
        windows, target = Evidence.from_mapping(json.loads(json.dumps(data)))
        key = s.SIGNAL, s.TARGET, s.ENTRY
        mark = target.prices[key]
        target.prices[key] = {
            "price": "cta_primary_raw",
            "identity": "ticker_mapped",
            "venue": mark["venue"],
            "source": "CTA.Summary.EODSUM.csv",
        }
        before = get_results(windows, target)[0]
        check(before["strict_paths"] == 199 and not before["admitted"], before)
        # Отдельный источник явно является портфелем фонда. Никто не меняет
        # цену. Даже при ее совпадении основание для dated должно быть проверено.
        update = mark | {"source": "IWB-fund-holdings-only", "identity": "dated"}
        return windows, target, {"prices": [update]}
    windows, target = Evidence.from_mapping(
        {"windows": data.pop("windows"), "settlements": data.pop("settlements")}
    )
    if case == "filled_after_close":
        s.find(data["orders"], order_id=s.SHARED_ORDER).update(
            decision_at=s.SHARED + "T16:01:00-05:00",
            registered_at=s.SHARED + "T16:02:00-05:00",
            outcome_at=s.SHARED + "T16:03:00-05:00",
        )
    elif case == "intraday_only":
        s.find(
            data["markets"], signal=s.SIGNAL, issue=s.TARGET, session=s.ENTRY
        ).update(
            print_at=s.ENTRY + "T11:00:00-05:00", status_at=s.ENTRY + "T10:59:59-05:00"
        )
    elif case == "conflicting_close":
        s.find(
            data["prices"], signal=s.NEXT_SIGNAL, issue=s.TARGET, session=s.SHARED
        ).update(close="999.00", mark_ref="synthetic://second/mark")
    elif case == "right_denied_but_paid":
        data["actions"][0].update(right="not_entitled")
    elif case == "unverified_status_continuity":
        s.find(
            data["markets"], signal=s.SIGNAL, issue=s.TARGET, session=s.ENTRY
        ).update(status_at="2024-06-11T15:59:59-04:00")
    elif case in ("documented_carry", "carry_before_decision"):
        install_carry(data, case == "documented_carry")
    else:
        check(case == "positive", case)
    return windows, target, data


def run(case):
    windows, target, data = prepare(case)
    try:
        import_json(data, target, windows, case == "fund_as_master")
        a, b = get_results(windows, target)
    except ValueError as exc:
        check(str(exc).strip() and case not in GOOD, case, exc)
        return False, {"error": str(exc)}
    check(not b["admitted"], case, "terminal must remain diagnostic")
    if case in GOOD:
        check(a["strict_paths"] == 200 and b["strict_paths"] == 200, case, a, b)
        check(a["admitted"] and b["verdict"] == "diagnostic_terminal_ready", case, a, b)
        if case == "documented_carry":
            check(b["registered_orders"] >= 2, case, b)
    if case == "carry_before_decision":
        passed = b["verdict"] == "diagnostic_terminal_ready"
    elif case == "conflicting_close":
        passed = a["admitted"] and b["verdict"] == "diagnostic_terminal_ready"
    else:
        passed = a["admitted"]
    return passed, {
        "first": a["verdict"],
        "width": a["strict_paths"],
        "last": b["verdict"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--case", choices=CASES)
    args = parser.parse_args()
    errors = []
    for case in [args.case] if args.case else CASES:
        passed, result = run(case)
        print(case, json.dumps(result, ensure_ascii=False, sort_keys=True), flush=True)
        if passed != (args.baseline or case in GOOD):
            errors.append(case)
    check(not errors, "Сверить отказы и положительные контроли", errors)


if __name__ == "__main__":
    main()
