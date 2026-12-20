"""Сохранить две сигнальные сессии EXPD как последующую диагностику."""

import importlib.util
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('a19_collect', HERE / 'collect.py')
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)


def main():
    target = collect.PRIVATE / 'crossstats/receipts_signal_controls.json'
    if target.exists():
        raise FileExistsError('снимок уже получен, повтор запроса не запускается')
    with ThreadPoolExecutor(max_workers=2) as pool:
        records = list(pool.map(collect.get_day, ['2020-04-30', '2020-07-31']))
    target.write_text(json.dumps(records, ensure_ascii=False, indent=2) + '\n')
    for r in records:
        print(r['day'], 'ftp', r['ftp'].get('sha256', r['ftp'].get('error')),
              'https', r['https'].get('sha256', r['https'].get('error')))


if __name__ == '__main__':
    main()
