"""Перенос сохраненных дневных уровней, конечных позиций и непогашенных прав."""
import csv
import hashlib
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
SCOPE = "PREFIX_R25_R33"
FINAL = "2020-02-28"
SOURCES = {
    "r55/results/sol_2/output/daily.csv": "22aee292b373186f5375bdc90e01cc34fb0253ed76aae36476edda34d9c2ae44",
    "r55/inputs/trades.csv": "974d166ead538dd2cf19ba99d02447aa8c99fed52fe7cee97a74823a07cd028a",
    "r55/inputs/positions.csv": "4e7c531b14dbec2bc6dd084bc94ba1d11dcb907634e9c27c7d69c375ede58cff",
    "r50/results/sol_3/output/rights.csv": "c631ee0f37cf8aa06b124cb26e21cd6fe0ead9534c84c958d6d66591390dc0ca",
}


def require(ok, *info):
    if not ok:
        raise ValueError(("STOP", *info))


def write(folder, name, rows):
    with (folder / name).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(folder):
    kit, data = [], {}
    for location, digest in SOURCES.items():
        path = HQ / location
        require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, location)
        kit.append(dict(path=path.relative_to(HQ.parents[1]).as_posix(), sha256=digest))
        with path.open(encoding="utf-8", newline="") as file:
            data[path.stem] = list(csv.DictReader(file))
        require(all(r["scope"] == SCOPE for r in data[path.stem]), location, SCOPE)
    fields = "scope model fee_bp date cash_micro pending_micro rights_micro equity_micro nav_micro status".split()
    daily = [{k: row[k] for k in fields} for row in data["daily"]]
    require(len(daily) == len({(r["model"], r["fee_bp"], r["date"]) for r in daily}) == 738, "days")
    terminal = [r for r in data["positions"] if r["date"] == FINAL]
    prices = {}
    for r in terminal:
        p = int(r["cents"])
        require(p > 0 and int(r["shares"]) > 0 and prices.setdefault(r["security_id"], p) == p, r)
    require(len(prices) == 11 and len(terminal) == 30 and len(data["trades"]) == 64, "position")
    fields = "scope model security_id ex event_key quantity_before open_at_end_micro actual_credit actual_spendability".split()
    claims = [{k: r[k] for k in fields} for r in data["rights"] if r["status_at_end"] == "OPEN"]
    require(len(claims) == 18 and len({r["event_key"] for r in claims}) == 6, "claims")
    for m in "HBM":
        positions = [r for r in terminal if r["model"] == m]
        require(len(positions) == len({r["security_id"] for r in positions}) == (8 if m == "B" else 11), m)
        held = sum(int(r["shares"]) * int(r["cents"]) * 10000 for r in positions)
        opened = sum(int(r["open_at_end_micro"]) for r in claims if r["model"] == m)
        for rate in ("0", "3", "5", "10", "25", "50"):
            rows = sorted((r for r in daily if (r["model"], r["fee_bp"]) == (m, rate)),
                          key=lambda r: r["date"])
            require(len(rows) == 41 and rows[0]["date"] == "2019-12-31" and rows[-1]["date"] == FINAL, m, rate)
            r = rows[-1]
            require(int(r["pending_micro"]) == 0 and int(r["equity_micro"]) == held and
                    int(r["rights_micro"]) == opened and r["status"] in ("FIXED", "PRO_FORMA"), m, rate)
            require(int(r["cash_micro"]) + opened + held == int(r["nav_micro"]), m, rate, "balance")
    folder.mkdir()
    for name, rows in (("kit", kit), ("daily", daily), ("trades", data["trades"]),
                       ("terminal", terminal), ("claims", claims)):
        write(folder, name + ".csv", rows)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
