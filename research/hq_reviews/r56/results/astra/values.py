"""Денежные величины на границе 28.02.2020, только оценка"""

import csv
import json
from dataclasses import dataclass
from decimal import Decimal as Dec, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from io import StringIO
from pathlib import Path

SCOPE = "PREFIX_R25_R33"
DATE = "2020-02-28"
MODELS = ("B", "H", "M")
PAIRS = ("B-H", "H-M", "B-M")
FEES = (0, 3, 5, 10, 25, 50)
RADII = (0, 1, 10, 25, 50, 100, 500)
WEALTH = 100_000_000_000
PIN = "d6d020db30b265cb8c84ecf5ad26d65c9939cfcb6a0df5fa72cd4c54c12ec1ff"


def check(ok, detail):
    if not ok:
        raise ValueError(f"STOP: {detail}")


def log_bp(ratio):
    with localcontext() as ctx:
        ctx.prec = 70
        return (Dec(ratio.numerator) / Dec(ratio.denominator)).ln() * 5000


def text(x):
    return format(x, ".18f")


def read_inputs(root):
    manifest = Path(__file__).with_name("inputs.json").read_bytes()
    check(sha256(manifest).hexdigest() == PIN, "inputs.json")
    config = json.loads(manifest)
    handoff = "research/hq_reviews/r56/inputs/handoff.sha256"
    files = {handoff: config["protocol"][handoff], **config["inputs"]}
    counts = {"daily": 738, "terminal": 30, "claims": 18}
    tables = {}
    for rel, digest in files.items():
        path = root / rel
        check(path.is_file(), rel)
        raw = path.read_bytes()
        check(sha256(raw).hexdigest() == digest, rel)
        if path.stem in counts:
            rows = list(csv.DictReader(StringIO(raw.decode("utf-8"))))
            check(len(rows) == counts[path.stem], rel)
            check(all(r["scope"] == SCOPE and r["model"] in MODELS for r in rows), rel)
            tables[path.stem] = rows
    return tables


@dataclass(frozen=True)
class Book:
    cash: int
    rights: int
    mark: int
    net: tuple[int, ...]
    status: str

    @property
    def base(self):
        return self.cash + self.rights + sum(self.net)

    def value(self, drops_bp):
        return self.base - Q(sum(e * r for e, r in zip(self.net, drops_bp, strict=True)), 10000)


def load(root):
    tables = read_inputs(root)
    stocks, qty = {}, {}
    for row in tables["terminal"]:
        key, model = row["security_id"], row["model"]
        quote = row["symbol"], int(row["cents"])
        check(row["date"] == DATE and stocks.setdefault(key, quote) == quote, key)
        n = int(row["shares"])
        check(n > 0 and quote[1] > 0 and (model, key) not in qty, key)
        qty[model, key] = n
    ids = sorted(stocks)
    names = tuple(stocks[i][0] for i in ids)
    check(len(ids) == len(set(names)) == 11, "terminal")
    books = {}
    for model in MODELS:
        claims = [r for r in tables["claims"] if r["model"] == model]
        check(len({r["event_key"] for r in claims}) == len(claims) == 6, model)
        rights = sum(int(r["open_at_end_micro"]) for r in claims)
        gross = tuple(qty.get((model, i), 0) * stocks[i][1] for i in ids)
        for b in FEES:
            days = {r["date"]: r for r in tables["daily"]
                    if r["model"] == model and int(r["fee_bp"]) == b}
            check(len(days) == 41 and int(days["2019-12-31"]["nav_micro"]) == WEALTH, model)
            day = days[DATE]
            cash, mark = int(day["cash_micro"]), int(day["nav_micro"])
            check(cash + rights > 0 and int(day["pending_micro"]) == 0, "cash")
            check(int(day["rights_micro"]) == rights, "rights")
            check(int(day["equity_micro"]) == 10000 * sum(gross) == mark - cash - rights, "mark")
            check(day["status"] in ("FIXED", "PRO_FORMA"), "status")
            net = tuple((10000 - b) * v for v in gross)
            books[b, model] = Book(cash, rights, mark, net, day["status"])
    return names, books


def scope(books, b, pair):
    status = "PRO_FORMA" if any(books[b, k].status == "PRO_FORMA" for k in MODELS if k in pair) else "FIXED"
    return dict(scope=SCOPE, valuation="EXIT_ESTIMATE", fee_bp=b, pair=pair, status=status)


def marked(books):
    for b in FEES:
        for model in MODELS:
            v = books[b, model]
            yield dict(scope=SCOPE, valuation="EXIT_ESTIMATE", fee_bp=b, model=model, status=v.status,
                       cash_micro=v.cash, rights_micro=v.rights, mark_micro=v.mark,
                       cost_micro=v.mark - v.base, net_micro=sum(v.net), exit_micro=v.base,
                       mark_mean_bp=text(log_bp(Q(v.mark, WEALTH))),
                       exit_mean_bp=text(log_bp(Q(v.base, WEALTH))))
