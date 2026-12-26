"""Перенос сохраненных дневных уровней, позиций на четырех срезах и начисленных прав."""
import csv
import hashlib
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
SCOPE = "PREFIX_R25_R33"
FINAL = "2020-02-28"
SOURCES = {
    "r56/inputs/daily.csv": "a91787287665b5191d87bae823f21be23c38de7c0038266d5ad8083137aabfe2",
    "r56/inputs/trades.csv": "974d166ead538dd2cf19ba99d02447aa8c99fed52fe7cee97a74823a07cd028a",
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
    daily = [r for r in data["daily"] if r["fee_bp"] in ("3", "10")]
    require(len(daily) == len({(r["model"], r["fee_bp"], r["date"]) for r in daily}) == 246, "days")
    require(all(r["date"] <= FINAL and r["status"] == "FIXED" for r in daily), "funding")
    require(len(data["positions"]) == 120 and len(data["trades"]) == 64, "position")
    fields = "scope model security_id ex event_key quantity_before per_share_micro grant_micro paid_conditional_date paid_by_end_micro open_at_end_micro status_at_end actual_credit actual_spendability".split()
    rights = [{k: r[k] for k in fields} for r in data["rights"]]
    require(len(rights) == len({(r["model"], r["event_key"]) for r in rights}) == 36, "rights")
    for r in rights:
        require(r["ex"] <= FINAL and r["paid_conditional_date"] <= FINAL, "event dates")
        require(bool(r["paid_conditional_date"]) == (r["status_at_end"] == "PAID_CONDITIONAL"), "event status")
    for r in data["positions"]:
        require(r["date"] in ("2020-01-02", "2020-01-31", "2020-02-03", FINAL), "snapshot")
    folder.mkdir()
    kit_rows = (("kit", kit), ("daily", daily), ("trades", data["trades"]),
                ("positions", data["positions"]), ("rights", rights))
    for name, rows in kit_rows:
        write(folder, name + ".csv", rows)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
