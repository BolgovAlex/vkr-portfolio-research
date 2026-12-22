"""Независимые искусственные снимки для проверки приема M"""

import csv
from fractions import Fraction
from io import StringIO
from pathlib import Path

from adapter import PinnedPacket, Refusal, digest, encode


R25 = Path("research/hq_reviews/r25")
DECISION = "research/hq_reviews/r26/results/sol_1/decision.py"
FE = "CUSIP.337932107"
PFE = "CUSIP.717081103"


def csv_bytes(fields, rows):
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode()


def rows(raw):
    return list(csv.DictReader(StringIO(raw.decode(), newline=""), strict=True))


def pin_fixture(catalog, forecast, files):
    """Закрепить введенные автором условия искусственного снимка до bind"""
    key = forecast.model, forecast.signal
    hashes = {name: digest(raw) for name, raw in files.items()}
    hashes["forecast.json"] = digest(forecast.files["forecast.json"])
    declared = dict(model=key[0], signal=key[1], complete=True, hashes=hashes)
    pin = encode(declared)
    return PinnedPacket(catalog.bind(forecast, files, declared), pin, digest(pin))


def make_fixture(sources, catalog, forecast, *, security_id=None, quantity=0):
    signal = forecast.signal
    decision = sources.module(DECISION, "decision")
    window = next(row for row in catalog.csv(R25 / "inputs/windows.csv") if row["signal"] == signal)
    universe = tuple(row for row in catalog.csv(R25 / "inputs/universe.csv") if row["signal"] == signal)
    marks = tuple(row for row in catalog.csv(R25 / "results/sol_1/output/marks.csv") if row["signal"] == signal)
    nav = Fraction(100000)
    positions = ()
    if security_id is not None:
        positions = (dict(model="M", signal=signal, security_id=security_id, held_shares=str(quantity)),)
        if quantity:
            quote = next(row for row in marks if row["security_id"] == security_id)
            if quote["admission"] == "CONDITIONAL":
                nav += quantity * Fraction(quote["mark_usd"])
    state = dict(model="M", signal=signal, nav_usd=str(nav), settled_usd="100000",
                 unsettled_usd="0", rights_usd="0")
    try:
        own = decision.prepare(state, positions, inventory_complete=True,
                               inventory_as_of_utc=f"{signal}T23:00:00+00:00",
                               window=window, universe=universe, marks=marks)
    except decision.Refusal as err:
        raise Refusal(err.status, err.key, str(err)) from None
    files = {"state.csv": csv_bytes(decision.STATE, (own.state,)),
             "holdings.csv": csv_bytes(decision.HOLDINGS, own.holdings),
             "marks.csv": csv_bytes(decision.MARKS, own.marks)}
    return pin_fixture(catalog, forecast, files)
