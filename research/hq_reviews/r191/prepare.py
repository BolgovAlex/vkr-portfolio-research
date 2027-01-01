"""Извлечь только ранее опубликованные суммы по режимам."""

import argparse
import csv
import io
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


def extract():
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["version", "book", "regime", "weight", "status", "nav_usd"])
    paired = {}
    for version, name in zip(feed.VERSIONS, feed.INPUTS, strict=True):
        with (feed.ROOT / name).open(encoding="utf-8", newline="") as source:
            for r in csv.DictReader(source):
                i = int(r["scenario" if version == "R19" else "regime"])
                if version == "R19":
                    b = r["policy"]
                    status = r["status"]
                    digest = r["input_sha256"]
                    if (
                        (r["expected_origin"], r["expected_terminal"])
                        != ("2019-12-31", "2020-12-30")
                        or len(digest) != 64
                        or paired.setdefault(i, digest) != digest
                    ):
                        raise ValueError("STOP unpaired")
                    if status == "PASS":
                        capital = Decimal(r["nav_usd"])
                        if (
                            r["last_reconciled"],
                            r["transitions"],
                            r["digest_checks"],
                        ) != ("2020-12-30", "252", "4") or capital + Decimal(
                            r["loss_usd"]
                        ) != feed.CASH:
                            raise ValueError("STOP annual total")
                    else:
                        if r["nav_usd"] or r["loss_usd"]:
                            raise ValueError("STOP unexpected amount")
                        capital = None
                else:
                    b = r["model"]
                    status = r["annual_status"]
                    if status == "COMPLETE":
                        if (r["last_verified"], r["sessions"], r["continuation"]) != (
                            "2020-12-30",
                            "252",
                            "OK",
                        ):
                            raise ValueError("STOP incomplete year")
                        status = "PASS"
                        capital = Decimal(int(r["terminal_micro"])).scaleb(-6)
                    else:
                        if r["terminal_micro"] or r["continuation"] != "STOP":
                            raise ValueError("STOP continuation")
                        capital = None
                writer.writerow([version, b, i, r["weight"], status, capital])
    raw = out.getvalue()
    feed.parse(csv.DictReader(io.StringIO(raw)))
    return raw.encode("utf-8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    buf = extract()
    if args.write:
        with feed.FILE.open("xb") as target:
            target.write(buf)
    elif buf != feed.FILE.read_bytes():
        raise SystemExit("STOP shared data")
    print("coverage 18 rows, 2 versions OK")
