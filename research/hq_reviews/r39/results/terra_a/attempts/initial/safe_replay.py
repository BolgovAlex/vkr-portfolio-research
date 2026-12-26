"""Повтор предварительного результата с фильтром BEFORE до проверки строк"""

import csv
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'code'))
import run
import source

original_csv_rows = source.csv_rows


def before_filtered_rows(raw, fields):
    if fields != source.POSITION_FIELDS:
        return original_csv_rows(raw, fields)
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        source.require(tuple(reader.fieldnames or ()) == fields, 'invalid CSV header')
        rows = [row for row in reader if row.get('case') == 'BEFORE']
    except (csv.Error, UnicodeError) as error:
        raise source.Stop('malformed CSV') from error
    source.require(rows and all(None not in row and all(isinstance(value, str) for value in row.values()) for row in rows),
                   'empty or malformed BEFORE CSV')
    return rows


source.csv_rows = before_filtered_rows
if len(sys.argv) != 3:
    raise SystemExit('usage: safe_replay.py REPOSITORY_ROOT NEW_OUTPUT_DIRECTORY')
raise SystemExit(run.main(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
