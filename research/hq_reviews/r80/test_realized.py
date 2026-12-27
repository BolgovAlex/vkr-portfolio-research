"""Проверки датировки и пропусков на искусственных входах"""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("realized", Path(__file__).with_name("realized.py"))
realized = importlib.util.module_from_spec(spec)
spec.loader.exec_module(realized)


def run():
    dates = ["2020-01-02", "2020-01-03", "2020-01-06"]
    e, d, u = dates
    prices = {(day, "A"): "1000" for day in dates}

    def event(day, amount="0.5"):
        return dict(date=day, cash_usd=amount, kind="dividends", trading="1", status="CONDITIONAL")
    compute = realized.outcome
    baseline = compute("A", dates, prices, [event(e), event(u)])
    assert baseline[-3:] == ("1/20", "CONDITIONAL", "")
    assert compute("A", dates, prices, [event(e, "100"), event(u)]) == baseline
    assert compute("A", dates, prices, [event(u), event("2020-01-07", "80")]) == baseline
    assert compute("A", dates, prices, [event(d, "0")])[-3] == "0"
    for patch in ({"status": "STOP"}, {"kind": "splits"}, {"trading": "0"}, {"cash_usd": ""}):
        bad = dict(event(d), **patch)
        assert compute("A", dates, prices, [bad])[-3:] == ("", "UNKNOWN", d)
    for day in dates:
        masked = dict(prices)
        masked[day, "A"] = ""
        result = compute("A", dates, masked, [])
        assert result[-3:] == ("", "UNKNOWN", day) and result[5] == int(day == d)
    print("PASS synthetic outcomes")


if __name__ == "__main__":
    run()
