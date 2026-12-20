"""Получить входы версии 1 из Kaggle вне дерева Git, сверить длины и SHA-256"""

import argparse
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
PINS = json.loads((HERE / "inputs.json").read_bytes())
URL = (
    "https://www.kaggle.com/api/v1/datasets/download/"
    "rinapetuhova/moex-2010-2026/moex_dataset%2F{}?datasetVersionNumber=1"
)
BLOCK = 8 * 1024 * 1024


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024**2), b""):
            h.update(chunk)
    return {"bytes": path.stat().st_size, "sha256": h.hexdigest()}


def load(name, root, expected):
    total = expected["bytes"]
    final = root / name
    if final.exists():
        if digest(final) != expected:
            raise ValueError(f"{name} уже существует с другими байтами")
        return
    with TemporaryDirectory(dir=root) as tmp:

        def part(start):
            end = min(start + BLOCK, total)
            dest = Path(tmp) / str(start)
            headers = {"Accept-Encoding": "identity"}
            if total > BLOCK:
                headers["Range"] = f"bytes={start}-{end - 1}"
            for attempt in range(3):
                try:
                    with urlopen(Request(URL.format(name), headers=headers), timeout=120) as resp:
                        if total > BLOCK:
                            label = f"bytes {start}-{end - 1}/{total}"
                            if resp.status != 206 or resp.headers.get("Content-Range") != label:
                                raise ValueError("сервер изменил выдачу по частям")
                        buf = resp.read(end - start + 1)
                    if len(buf) != end - start:
                        raise OSError("неполный ответ")
                    dest.write_bytes(buf)
                    return dest
                except (URLError, OSError):
                    if attempt == 2:
                        raise RuntimeError(f"не удалось получить {name} по смещению {start}") from None
                    time.sleep(2**attempt)

        partial = Path(tmp) / name
        with ThreadPoolExecutor(max_workers=4) as pool, partial.open("xb") as f:
            for path in pool.map(part, range(0, total, BLOCK)):
                f.write(path.read_bytes())
        if digest(partial) != expected:
            raise ValueError(f"остановка по SHA-256 для {name}")
        os.link(partial, final)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input_dir", type=Path)
    cli.add_argument("--ru2", action="store_true", help="добавить исходный файл реестров для RU2")
    args = cli.parse_args()
    root = args.input_dir.resolve()
    if root.is_relative_to(HERE.parents[1]):
        raise SystemExit("выберите каталог вне рабочей копии Git")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in ("security_descriptions.csv", "market_history.csv"):
        load(name, root, PINS[name])
        print(name, PINS[name]["sha256"])
    if args.ru2:
        extra = json.loads((HERE / "ru2" / "source.json").read_bytes())["dividends.csv"]
        load("dividends.csv", root, extra)
        print("dividends.csv", extra["sha256"])
