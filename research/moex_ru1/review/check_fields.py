"""Дополнительная адресная сверка двух полей на границе решения, без публикации цен"""

import argparse
import csv
import hashlib
import json
import ssl
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
REFERENCE = "2021-02-26"
DAY = "2021-03-15"


def check(ok, why):
    if not ok:
        raise ValueError(why)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input_dir", type=Path)
    cli.add_argument("--ca", type=Path, help="PEM для HTTPS, если сертификат не входит в системный набор")
    options = cli.parse_args()
    context = ssl.create_default_context(cafile=str(options.ca) if options.ca else None)
    root = HERE.parent
    pins = json.loads((root / "inputs.json").read_bytes())
    file = options.input_dir / "market_history.csv"
    h = hashlib.sha256()
    with file.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            h.update(chunk)
    check(h.hexdigest() == pins[file.name]["sha256"], "входные данные")
    with (root / "schedule.csv").open() as f:
        (m,) = [r for r in csv.DictReader(f) if r["month"] == "2021-03"]
    names = set(m["ranked_names"].split("|"))
    check(m["anchor"] == REFERENCE and len(names) == 10, "состав")

    def put(table, row):
        d, k = row["TRADEDATE"], row["SECID"]
        if d not in (REFERENCE, DAY) or k not in names:
            return
        if row["BOARDID"] == "TQBR" and str(row["TRADINGSESSION"]) == "3" and row["CURRENCYID"] == "SUR":
            check((d, k) not in table, "повтор ключа")
            table[d, k] = tuple(Decimal(row[x]) for x in ("LEGALCLOSEPRICE", "CLOSE"))

    archive, live = {}, {}
    with file.open(encoding="utf-8-sig", newline="") as src:
        for row in csv.DictReader(src):
            put(archive, row)
    with (HERE / "iss_receipts.csv").open() as f:
        pages = list(csv.DictReader(f))
    for page in pages:
        url = page["source"]
        parsed = urlparse(url)
        check(
            parsed.scheme == "https"
            and parsed.netloc == "iss.moex.com"
            and page["trade_date"] in (REFERENCE, DAY),
            "адрес или дата",
        )
        with urlopen(url, context=context, timeout=30) as resp:
            check(resp.geturl() == url, "перенаправление")
            data = resp.read()
        check(hashlib.sha256(data).hexdigest() == page["sha256"], "версия ответа ISS изменилась")
        result = json.loads(data, parse_float=Decimal)
        cursor = result["history.cursor"]["data"][0]
        check(cursor[:2] == [int(page["start"]), int(page["total"])], "страница ISS")
        for a in result["history"]["data"]:
            row = dict(zip(result["history"]["columns"], a, strict=True))
            check(row["TRADEDATE"] == page["trade_date"], "чужая дата")
            put(live, row)
    check(len(archive) == 20 and live == archive, "расхождение полей")
    print("PASS 20 ключей, 40 сопоставленных значений, 2 даты")


if __name__ == "__main__":
    main()
