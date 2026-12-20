"""Получить ограниченные входы RU2 без публикации исходных строк"""

import argparse
import csv
import hashlib
import importlib.util
import io
import json
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ru1", HERE.parent / "run.py")
ru = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ru)


def events(root, identities):
    data = (root / "dividends.csv").read_bytes()
    pin = json.loads((HERE / "source.json").read_bytes())["dividends.csv"]
    ru.check(
        len(data) == pin["bytes"] and hashlib.sha256(data).hexdigest() == pin["sha256"], "версия реестра"
    )
    out = {}
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig")), delimiter=";"):
        d, k = row["registryclosedate"], row["secid"]
        if not "2020-01-01" <= d <= "2021-12-31" or k not in identities:
            continue
        ru.check(date.fromisoformat(d).isoformat() == d and (d, k) not in out, "дата реестра")
        ru.check(row["isin"] == identities[k] and row["currencyid"] == "RUB", "ключ реестра")
        out[d, k] = {s: row[s] for s in ("secid", "isin", "registryclosedate", "value", "currencyid")}
    ru.check(len(out) == 102, "покрытие реестра")
    return [out[t] for t in sorted(out)]


def slices(root):
    identities = {}
    for r in ru.source(root, "security_descriptions.csv"):
        key = r["SECID"]
        if key in ru.CANDIDATES:
            ru.check(
                key not in identities and r["TYPE"] == "common_share" and r["ISIN"].startswith("RU"), "выпуск"
            )
            identities[key] = r["ISIN"]
    ru.check(len(set(identities.values())) == 29, "число выпусков")
    quotes = {}
    for row in ru.source(root, "market_history.csv"):
        if not ru.selected(row) or row["SECID"] not in identities:
            continue
        key = (row["TRADEDATE"], row["SECID"])
        ru.check(key not in quotes, "повтор наблюдения")
        quotes[key] = {
            f: row[f]
            for f in (
                "TRADEDATE",
                "SECID",
                "BOARDID",
                "CURRENCYID",
                "TRADINGSESSION",
                "NUMTRADES",
                "VOLUME",
                "VALUE",
                "OPEN",
                "LOW",
                "HIGH",
                "CLOSE",
                "LEGALCLOSEPRICE",
            )
        }
    keys = sorted(quotes)
    dates = sorted({d for d, _ in keys})
    ru.check(len(dates) == 569 and len(keys) == 569 * 29, "панель RU1")
    return {
        "issues": [{"ticker": k, "candidate_isin": v} for k, v in sorted(identities.items())],
        "calendar": [{"trade_date": d} for d in dates],
        "prices": [quotes[k] for k in keys],
        "registers": events(root, identities),
    }


def materialize(root):
    ru.check(not root.is_relative_to(HERE.parents[2]), "нужен каталог вне Git")
    dest = root / "ru2"
    dest.mkdir(mode=0o700, exist_ok=True)
    pins = json.loads((HERE / "slices.json").read_bytes())
    for name, rows in slices(root).items():
        stream = io.StringIO()
        out = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        out.writeheader()
        out.writerows(rows)
        content = stream.getvalue().encode()
        digest = hashlib.sha256(content).hexdigest()
        ru.check({"rows": len(rows), "sha256": digest} == pins[name], name)
        path = dest / (name + ".csv")
        if not path.exists():
            with path.open("xb") as f:
                f.write(content)
        ru.check(path.read_bytes() == content, name)
        print(path.name, len(rows), digest)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input_dir", type=Path)
    materialize(cli.parse_args().input_dir.resolve())
