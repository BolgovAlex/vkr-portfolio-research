"""Two terminal valuation checks on the archived conservative 20% cap.
No changes to trades, access, cash availability or the market holdout.
"""
import gzip
import json
import sys
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

HASHES = {
    "paths.json.gz": "392b61a7a54295722c022f91d16b745cd0f17deed7b2124869f664b0bd2ffccb",
    "transfer/paths.json.gz": "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73",
    "protocol.json": "1832e3164d758b5af9d9dd8ea4a8c9a3c1a86548cab8a87e12e4ace6588f36a7",
    "transfer/protocol.json": "c1afffac6a4e55dc678c9f310c27f4cd2c50861c283b005ec6a5321cf17a6337",
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def probe(root):
    data = {p: (root / p).read_bytes() for p in HASHES}
    for path, digest in HASHES.items():
        require(sha256(data[path]).hexdigest() == digest, path)
    plan = json.loads(data["protocol.json"])
    transfer = json.loads(data["transfer/protocol.json"])
    runs = json.loads(gzip.decompress(data["transfer/paths.json.gz"]))
    require(set(runs) == set(transfer["calendars"]), "calendars")
    runs[plan["origin"]] = json.loads(gzip.decompress(data["paths.json.gz"]))
    require(len(runs) == 3, "three calendars")
    for method in ("markowitz", "kelly"):
        rows = []
        for date, reports in runs.items():
            require([r["mode"] for r in reports] == plan["regimes"], date)
            for report in reports:
                weight = Q(report["market"]["weight"])
                books = report["results"][f"conservative/{method}/20"]
                require(set(books) == set(plan["access"]), "access")
                for access, book in books.items():
                    # Each row has >1% mass under at least one endpoint law.
                    mass = weight if access == "base" else weight / 2
                    require(mass > Q(1, 100) and book["complete"], access)
                    loss, equity = Q(book["loss_usd"]), Q(book["retained_equity_usd"])
                    require(equity >= 0 and loss + Q(book["nav_usd"]) == 100000, access)
                    rows.append((loss, equity, (date, report["mode"], access)))
        require(len(rows) == 45, method)
        for error in (Q(0), Q(1, 100)):
            haircut = Q(1, 5) + Q(4, 5) * error
            worst = max(loss + haircut * equity for loss, equity, _ in rows)
            active = [key for loss, equity, key in rows if loss + haircut * equity == worst]
            print(method, "eps", error, "max_VaR99", worst, "slack_USD", 10000 - worst, active)
        edges = [((10000 - loss - Q(1, 5) * equity) / (Q(4, 5) * equity), key)
                 for loss, equity, key in rows if equity]
        require(all(loss <= 10000 for loss, equity, _ in rows if not equity), "cash")
        require(edges and 0 <= min(edges)[0] < 1, method)
        print(method, "last_passing_eps_at_zero_extra_loss", min(edges)[0],
              [key for e, key in edges if e == min(edges)[0]])


if __name__ == "__main__":
    probe(Path(sys.argv[1]))
