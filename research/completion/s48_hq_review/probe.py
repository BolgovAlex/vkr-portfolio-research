"""Независимые контрпримеры к положительному допуску S48. Только синтетика."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from research.completion.s48_admission import synthetic as s


def cases():
    yield "positive", s.fixture(), s.TARGET
    # В книге достаточно других чистых путей. Проблемный выпуск исчезает
    # из проверки счета, если учитываются только успешные регистрации.
    extra = "fixture-201"
    with patch.object(s, "ISSUES", s.ISSUES + (extra,)):
        data = s.fixture()
    data["books"][0]["active_issues"] = s.ISSUES
    s.find(data["orders"], issue=extra)["registration_ref"] = ""
    yield "missing_registration_201", data, extra

    close = dict(signal=s.SIGNAL, issue=s.TARGET, session=s.SHARED)
    for label, group, lookup, values in [
        ("crossstats_url", "markets", close,
         dict(source="https://www.nasdaqtrader.com/Files/crosses/CrossStats20260102.txt",
              print_ref="258256", crossstats=True)),
        ("blank_outcome", "orders", dict(order_id=s.SHARED_ORDER), dict(outcome_ref=" ")),
        ("blank_opening", "books", dict(signal=s.SIGNAL), dict(opening_ref="   ")),
        ("other_fill", "orders", dict(order_id=s.SHARED_ORDER),
         dict(outcome_ref=s.reference("fill", "entry-fixture-002"))),
        ("delivery_before_merger", "actions", dict(event_id=s.EVENT),
         dict(delivered_at="2025-12-01T10:00:00-05:00")),
        ("cash_before_merger", "actions", dict(event_id=s.EVENT),
         dict(posted_at="2025-12-01T10:00:00-05:00", available_at="2025-12-01T10:00:01-05:00")),
        ("wrong_event_link", "events", dict(event_id=s.EVENT), dict(issue=s.ISSUES[1])),
    ]:
        data = s.fixture()
        s.find(data[group], **lookup).update(values)
        yield label, data, s.TARGET


def run(folder):
    results = {}
    for label, data, issue in cases():
        try:
            paths, summary = s.replay(folder, label, deepcopy(data))[0]
        except ValueError as exc:
            if label == "positive":
                raise
            if not str(exc).strip():
                raise
            results[label] = dict(input_error=str(exc))
            continue
        results[label] = {
            k: summary[k] for k in ("strict_paths", "width_pass", "account_complete", "admitted")
        }
        results[label]["reasons"] = sorted({reason for _, reason, _ in paths[issue][1]})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="Повтор контрпримеров на c95b2dd2")
    args = parser.parse_args()
    control = s.run()
    if (control["strict_width_sequence"] != [200, 199, 200]
            or control["status_removed"]["reasons"] != ["trade_status_unverified"]):
        raise SystemExit("Разошелся принятый контроль S48")
    with TemporaryDirectory() as temp:
        results = run(Path(temp))
    print(json.dumps(results, ensure_ascii=False, sort_keys=True, indent=2))
    if not results.pop("positive")["admitted"]:
        raise SystemExit("Не прошла полная синтетическая книга")
    if args.baseline:
        if len(results) != 8 or not all(r.get("admitted") for r in results.values()):
            raise SystemExit("Изменились старые контрпримеры")
        missing = results["missing_registration_201"]
        if missing["reasons"] != ["order_registration_unverified"] or missing["strict_paths"] != 200:
            raise SystemExit("Изменился контроль 201-го выпуска")
        return
    bad = [name for name, row in results.items()
           if "input_error" not in row and (row["admitted"] or row["account_complete"]
                                           or not row["reasons"])]
    if bad:
        raise SystemExit("Не исключены необоснованные допуски или нет причины: " + ", ".join(bad))
    # При отклонении при загрузке ревьюер отдельно проверяет содержание причины.
    print("Все восемь противоречивых подач остановлены")


if __name__ == "__main__":
    main()
