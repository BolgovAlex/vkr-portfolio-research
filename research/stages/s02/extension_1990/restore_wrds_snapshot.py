"""Restore the frozen CSV from the publicly available WRDS table."""

import argparse
import csv
from hashlib import sha256
from html.parser import HTMLParser
from io import StringIO
from pathlib import Path


EXPECTED_SHA256 = "d92eebe8a68309fa3879e256eb3b07c4d18bb5bdec70b678246be1d31a489420"
FIELDS = ("change", "permno", "company", "ticker_variants", "start", "end")


class ChangesTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_table = False
        self.row = None
        self.cell = None
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag == "table" and "c-table" in dict(attrs).get("class", "").split():
            self.in_table = True
        elif self.in_table and tag == "tr":
            self.row = []
        elif self.row is not None and tag == "td":
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if len(self.row) == len(FIELDS):
                self.rows.append(self.row)
            self.row = None
        elif tag == "table":
            self.in_table = False


def main():
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("html", type=Path)
    command.add_argument("csv", type=Path)
    args = command.parse_args()
    changes = ChangesTable()
    changes.feed(args.html.read_text(encoding="utf-8"))
    changes.close()
    stream = StringIO(newline="")
    rows = csv.writer(stream, lineterminator="\r\n")
    rows.writerow(FIELDS)
    rows.writerows(changes.rows)
    payload = stream.getvalue().encode("utf-8")
    actual = sha256(payload).hexdigest()
    if actual != EXPECTED_SHA256:
        raise ValueError(f"WRDS snapshot differs from the frozen release: {actual}")
    args.csv.write_bytes(payload)
    print(f"Verified {len(changes.rows)} WRDS rows")


if __name__ == "__main__":
    main()
