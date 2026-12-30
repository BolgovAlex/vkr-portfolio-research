"""Просмотр опубликованных версий учебного интервала."""

import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


TASK = Path("research/hq_reviews/r110")
ROLE = Path(__file__).resolve().parent
PARTS = (("left", "Q", -1), ("right", "Q", 0), ("event", "E", 0))


def load(name):
    path = ROLE / f"{name}.py"
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def snapshot(book, key, end, asof, versions):
    selected = versions.pair(book, key, end, asof)
    result = {}
    for (field, kind, shift), record in zip(PARTS, selected):
        month = end + shift
        visible = versions.published_versions(book, kind, key, month, asof)
        result[field] = dict(month=month, selected=record, visible=list(visible))
    return dict(key=key, end=end, asof=asof, scope="TEST", money_unit="conditional_cent", **result)


def _known(value):
    return "UNKNOWN" if value is None else str(value)


def render(state):
    labels = {"left": "Начальная отметка Q", "right": "Конечная отметка Q", "event": "Событие E"}
    lines = [f"TEST {state['key']}, интервал {state['end'] - 1} -> {state['end']}, публикации по шаг {state['asof']} включительно",
             "Цены и деньги в условных центах", ""]
    for field, _, _ in PARTS:
        part = state[field]
        lines.append(f"{labels[field]}, шаг {part['month']}")
        if not part["visible"]:
            lines.append("  UNKNOWN")
        for row in part["visible"]:
            marker = ("доступна отдельно" if part["selected"] is None else
                      "выбрана" if row == part["selected"] else "заменена")
            if row["kind"] == "Q":
                payload = f"обозначение {_known(row['ticker'])}, цена {_known(row['price'])}, допуск {_known(row['eligible'])}"
            else:
                payload = (f"тип {_known(row['mode'])}, акции {_known(row['num'])}/{_known(row['den'])}, "
                           f"деньги {_known(row['cash'])}, полнота {_known(row['complete'])}")
            lines.append(f"  Версия {row['rev']}, публикация {row['published']}, {marker}. {payload}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    versions, inputs = load("versions"), load("inputs")
    parser.add_argument("--key", required=True, choices=versions.KEYS)
    parser.add_argument("--end", required=True, type=int, choices=range(1, versions.LAST + 1), metavar="1..599")
    parser.add_argument("--asof", required=True, type=int, choices=range(versions.LAST + 1), metavar="0..599")
    parser.add_argument("--json", action="store_true", help="вывод всех видимых записей и выбранной версии")
    args = parser.parse_args()
    try:
        tape = Path.cwd() / TASK / "shared/tape.csv.gz"
        eligible = inputs.tape(tape, args.asof)
        state = snapshot(versions.build(eligible), args.key, args.end, args.asof, versions)
    except ValueError as error:
        status = "UNKNOWN" if str(error).startswith("UNKNOWN ") else "STOP"
        if args.json:
            print(json.dumps(dict(status=status, reason=str(error)), ensure_ascii=False))
        else:
            print(str(error))
        return 2
    print(json.dumps(state, ensure_ascii=False, indent=2) if args.json else render(state), end="\n" if args.json else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
