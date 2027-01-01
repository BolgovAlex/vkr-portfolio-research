"""Создание фиксированного примера без загрузки рыночных данных"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


def bar(t):
    symbols = ["TEST_" + c for c in "ABCDEFGHIJKL"]
    marks = {}
    for i, key in enumerate(symbols):
        base = (1000, 10000, 300, 2010, 1100, 3700, 4975, 525, 930, 8120, 1260, 3060)[i]
        move = ((t * (i + 3) + i * i) % 31 - 15) * 4 + (t % 7 - 3) * (i + 1)
        marks[key] = base if t == 72 else base * (1000 + move) // 1000
    if t == 73:
        marks.update(TEST_A=1010, TEST_C=305)
    omit = {t % 12, (t + 4) % 12} if t != 72 else {1, 8}
    return dict(
        step=t, active=[k for i, k in enumerate(symbols) if i not in omit], marks=marks
    )


def record(q, p):
    return dict(qty=q, price=p, fee=abs(q) * p * 3, net=-q * p * 10000 - abs(q) * p * 3)


def fixture():
    opening = dict(
        schema=feed.VERSION,
        step=72,
        cash=770000000,
        old=dict(TEST_A=11, TEST_B=1),
        claims={"71/D/TEST_B": 20000000},
        history=[bar(t) for t in range(73)],
    )
    close = dict(
        step=72,
        credits={"71/D/TEST_B": True},
        dividends=dict(TEST_A=25000, TEST_B=0),
        next=bar(73),
    )
    ticket = dict(
        sells=dict(TEST_A=[-2, 999], TEST_B=[-1, 9990]),
        buys=dict(TEST_C=[33, 300]),
        reserve=99029700,
    )
    case = dict(
        target=dict(TEST_A=9, TEST_C=33),
        ticket=ticket,
        sale_reports=dict(TEST_A=[-2, 999], TEST_B=[-1, 9990]),
        buy_reports=dict(TEST_C=[17, 300]),
        sales=dict(TEST_A=record(-2, 999), TEST_B=record(-1, 9990)),
        buys=dict(TEST_C=record(17, 300)),
        payments=dict(
            claims={
                "72/S/TEST_A": 19974006,
                "72/S/TEST_B": 99870030,
                "72/D/TEST_A": 275000,
            },
            credited=20000000,
            earned=275000,
            sales_net=119844036,
        ),
    )
    return {"open": opening, "orders": case, "close": close}


if __name__ == "__main__":
    feed.require(sys.argv[1:] in ([], ["--write"]), "режим")
    for name, obj in fixture().items():
        file = feed.HERE / "shared" / (name + ".json")
        content = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()
        if sys.argv[1:]:
            with file.open("xb") as f:
                f.write(content)
        else:
            feed.require(file.read_bytes() == content, "версия TEST")
    print("coverage TEST-184", feed.snapshot(feed.initial())["nav"])
