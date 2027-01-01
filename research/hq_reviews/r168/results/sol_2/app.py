"""Предупреждение по вымышленным сценариям одного портфеля"""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import ALERT_LEVEL, LOSS_LEVEL, tail, warns


EXAMPLE = {
    "H": ["-0.05"] * 2 + ["0.02"] * 8,
    "B": ["0.01"] * 10,
}


def _exact(value):
    if type(value) is int or isinstance(value, Fraction):
        return Fraction(value)
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", value):
        return Fraction(value)
    raise ValueError("Изменения задать конечными числами в долях, без знака %")


def _risk(values):
    if values is None:
        return None
    if not isinstance(values, list):
        raise ValueError("H и B должны быть списками месячных изменений")
    if not values or any(x is None for x in values):
        return None
    return tail(tuple(_exact(x) for x in values))


def _percent(rate):
    return f"{100 * rate:.8f}".rstrip("0").rstrip(".")


def _line(rate, occurrences=None):
    if rate is None:
        return {"decision": "UNKNOWN", "risk_percent": None, "share": None, "scenarios": None}
    return {
        "decision": "ALERT" if warns(rate) else "QUIET",
        "risk_percent": _percent(rate),
        "share": str(rate),
        "scenarios": occurrences,
    }


def forecast(document):
    """Прогнозная часть без доступа к месячному закрытию"""
    if not isinstance(document, dict) or set(document) - {"H", "B"}:
        raise ValueError("Учебный JSON содержит только два списка H и B")
    counts = {law: _risk(document.get(law)) for law in ("H", "B")}
    report = {
        law: _line(p.probability, dict(loss=p.count, total=p.total)) if p else _line(None)
        for law, p in counts.items()
    }
    h, b = counts.values()
    mix = _line(None)
    if h is not None and b is not None:
        pooled = dict(loss=h.count + b.count, total=h.total + b.total) if h.total == b.total else None
        mix = _line((h.probability + b.probability) / 2, pooled)
    report["MIX"] = mix
    return {
        "scope": "TEST",
        "status": "UNKNOWN" if h is None or b is None else "OK",
        "loss_threshold_percent": _percent(LOSS_LEVEL),
        "alert_threshold_percent": _percent(ALERT_LEVEL),
        "forecasts": report,
    }


def display(report):
    if report["status"] == "STOP":
        return "STOP - " + report["reason"]
    lines = [
        f"Учебные сценарии одного портфеля после комиссии - {report['status']}",
        f"Событие - изменение ≤ {report['loss_threshold_percent']}%, "
        f"предупреждение от {report['alert_threshold_percent']}%",
    ]
    for law, row in report["forecasts"].items():
        if row["decision"] == "UNKNOWN":
            lines.append(f"{law} - UNKNOWN, нет полного набора сценариев")
            continue
        pct = row["risk_percent"].replace(".", ",")
        text = "предупреждение" if row["decision"] == "ALERT" else "без предупреждения"
        sample = row["scenarios"]
        support = (f"{sample['loss']} из {sample['total']} сценариев" if sample
                   else f"взвешенная доля {row['share']}, вес 1/2 каждому закону")
        lines.append(f"{law} - {pct}% ({support}), {text}")
    return "\n".join(lines)


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Повтор поля JSON")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenarios", nargs="?", type=Path, help="Учебный JSON со сценариями H и B")
    parser.add_argument("--json", action="store_true", help="Машиночитаемый отчет")
    args = parser.parse_args()
    try:
        document = (EXAMPLE if args.scenarios is None else
                    json.loads(args.scenarios.read_text(encoding="utf-8"),
                               parse_float=Fraction, object_pairs_hook=_unique))
        result = forecast(document)
    except OSError:
        result = {"status": "STOP", "reason": "Не удалось прочитать учебный JSON"}
    except (ValueError, TypeError) as err:
        result = {"status": "STOP", "reason": str(err)}
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else display(result))
    return 0 if result["status"] == "OK" else 2


if __name__ == "__main__":
    raise SystemExit(main())
