"""Датированная выборка TEST, доступная на указанном закрытии."""

import argparse
from fractions import Fraction
from functools import lru_cache
import importlib.util
import json
from pathlib import Path

P = Path(__file__).resolve().parents[1]
CODES = tuple(f"X{i:02d}" for i in range(24))


def load(role, module):
    path = P / "results" / role / (module + ".py")
    spec = importlib.util.spec_from_file_location("r110_" + module, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tape = load("sol_2", "inputs").tape
versions = load("sol_2", "versions")
quotes = load("sol_4", "quotes")
total = load("sol_3", "total").total
sample = load("astra", "samples").sample
spans = load("sol_1", "persistence").spans


def event(row):
    if row is None:
        return None
    return {k: row[k] for k in ("mode", "num", "den", "cash", "complete")}


def combine(pair):
    start, end, raw = pair
    return total(quotes.price(start), quotes.price(end), event(raw))


class Panel:
    def __init__(self, asof, path=P / "shared/tape.csv.gz"):
        if type(asof) is not int or not 0 <= asof <= 599:
            raise ValueError("дата сборки")
        self.asof = asof
        self.book = versions.build(tape(path, asof))
        self.ret = lru_cache(maxsize=60000)(self._ret)

    def cutoff(self, u):
        if type(u) is not int or not 0 <= u <= self.asof:
            raise ValueError("выход за срез")

    def member(self, key, t):
        self.cutoff(t)
        q = versions.pick(self.book, "Q", key, t, t)
        # Проверяем схему Q, сама цена для включения в список не требуется
        quotes.price(q)
        return None if q is None else q["eligible"]

    def _ret(self, key, end, u):
        self.cutoff(u)
        return combine(versions.pair(self.book, key, end, u))

    def row(self, key, t, h, u):
        self.cutoff(u)
        return sample(key, t, h, u, self.member, self.ret)

    def explain(self, key, t, h):
        self.cutoff(t)
        item = self.row(key, t, h, self.asof)
        label = item[1] if item else None
        reasons = []
        if self.member(key, t) != 1:
            reasons.append("Нет подтвержденного допуска на сигнале")
        if t < h:
            reasons.append("Не хватает предыстории")
        missing = [
            s for s in range(max(1, t - h + 1), t + 1) if self.ret(key, s, t) is None
        ]
        if missing:
            reasons.append("Есть пропуски в истории")
        if self.asof == t:
            reasons.append("Следующий интервал еще не закончился")
        info = None
        if self.asof > t:
            left, right, e = versions.pair(self.book, key, t + 1, self.asof)
            info = dict(
                p0=quotes.price(left),
                p1=quotes.price(right),
                event=event(e),
                publication=None if e is None else e["published"],
            )
            if item and e is None:
                reasons.append("Нет сводного события")
            elif item and e["complete"] == 0:
                reasons.append("Полнота события не подтверждена")
            elif item and label is None:
                reasons.append("Нет необходимой положительной цены")
        return dict(
            scope="TEST",
            key=key,
            t=t,
            h=h,
            asof=self.asof,
            history=[str(x) for x in item[0]] if item else None,
            missing=missing,
            label=str(label) if label is not None else None,
            inputs=info,
            reasons=reasons,
        )


def render(row):
    lines = [f"TEST {row['key']}. Сигнал {row['t']}, сборка на шаге {row['asof']}"]
    history = row["history"]
    if history:
        avg = sum(map(Fraction, history)) / len(history)
        lines.append(
            f"На сигнале известны {len(history)} интервалов, среднее изменение {float(avg):.4%}"
        )
    else:
        lines.append("Полного набора признаков нет")
    if row["inputs"]:
        info = row["inputs"]
        lines.append(
            f"Цены в центах {info['p0'] if info['p0'] is not None else '?'} и {info['p1'] if info['p1'] is not None else '?'}"
        )
        e = info["event"]
        if e:
            lines.append(
                f"Версия сообщения на шаге {info['publication']}, число новых акций {e['num']}/{e['den']}, денежная часть {e['cash']} центов"
            )
    lines.extend(row["reasons"])
    label = row["label"]
    lines.append(
        "Метка следующего интервала UNKNOWN"
        if label is None
        else f"Метка следующего интервала {float(Fraction(label)):.4%}"
    )
    return "\n".join(lines)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--key", required=True, choices=CODES)
    p.add_argument("--signal", required=True, type=int)
    p.add_argument("--h", type=int, choices=(12, 36, 60), default=60)
    p.add_argument("--asof", required=True, type=int)
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    try:
        result = Panel(args.asof).explain(args.key, args.signal, args.h)
    except ValueError as exc:
        p.error(str(exc))
    print(
        json.dumps(result, ensure_ascii=False, indent=2)
        if args.json
        else render(result)
    )
