"""Repeat the 21 accepted research checks with the two exact data archives."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from subprocess import run
import sys
from zipfile import ZipFile

from tools.stage_close.s03 import ROOT, file_info, load_json


HERE = Path(__file__).resolve().parent
CHECKS = HERE / 'result.json'
PAIR = HERE.parent / 'reachable_guard_forecast_pair/result.json'
RAW_DIVIDENDS = ROOT / 'data/release_v1/dividends/raw'
DIVIDEND_NAMES = {
    f'{provider}_{ticker}.html'
    for provider in ('digrin', 'dividendhistory')
    for ticker in ('DD', 'FTV', 'PVH', 'RJF', 'ROL', 'ZBH')
    if (provider, ticker) != ('dividendhistory', 'PVH')
}
NASDAQ = ROOT / ('research/algorithm_growth/round6/nasdaq_exit_volume/'
                 'VKR_S09_NASDAQ_CROSSSTATS_52_SOURCES_2026-11-29.zip')


def prepare_dividends(records, archive_path):
    permitted = {(RAW_DIVIDENDS / name).relative_to(ROOT).as_posix() for name in DIVIDEND_NAMES}
    if len(records) != len(permitted) or {item['path'] for item in records} != permitted:
        raise ValueError('Оригиналы отличаются от принятого списка 11 файлов')
    missing = []
    for item in records:
        target = ROOT / item['path']
        if target.resolve() != target:
            raise ValueError(f'Недопустима ссылка вместо файла или каталога {item["path"]}')
        if not target.exists():
            missing.append((item, target))
        elif file_info(target) != item:
            raise ValueError(f'Найдены другие байты {item["path"]}')
    if not missing:
        return
    if archive_path is None:
        raise ValueError('Для отсутствующих оригиналов М04 укажите --dividends и публичный архив v1')
    with ZipFile(archive_path) as archive:
        restored = []
        for item, target in missing:
            data = archive.read(item['path'])
            if len(data) != item['bytes'] or sha256(data).hexdigest() != item['sha256']:
                raise ValueError(f'Архив не подтверждает точный вход {item["path"]}')
            restored.append((target, data))
    for target, data in restored:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dividends', type=Path, help='Публичный data_release_v1_raw_20261117.zip')
    parser.add_argument('--jobs', type=int, choices=range(1, 5), default=3)
    args = parser.parse_args()
    receipt = load_json(CHECKS)
    if file_info(NASDAQ)['sha256'] != receipt['nasdaq_execution_archive_sha256']:
        raise ValueError('Архив CrossStats не совпал')
    prepare_dividends(load_json(PAIR)['external_dividends'], args.dividends)

    def verify(item):
        label = item['stage']
        command = [sys.executable, '-B', '-m', f'research.mop_dynamic_policy.{label}', '--check']
        if label == 'auction_lag_capacity_2021.run':
            command.extend(('--snapshot', str(NASDAQ)))
        checked = run(command, cwd=ROOT, capture_output=True, text=True)
        print(f'{label} - {checked.returncode}', flush=True)
        if checked.returncode:
            print(checked.stdout + checked.stderr, file=sys.stderr)
        return checked.returncode

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        codes = list(pool.map(verify, receipt['checks']))
    if any(codes):
        raise SystemExit(1)
    print(f'Совпали квитанции {len(codes)} расчетов')


if __name__ == '__main__':
    main()
