"""Записать автономный HTML с проверкой версии без перезаписи файлов"""

from hashlib import sha256
from pathlib import Path
import argparse, sys


def save(path):
    here = Path(__file__).resolve().parent
    blob = (here / "output/report.html").read_bytes()
    item = "research/hq_reviews/r220/acceptance/output/report.html"
    values = [
        v.partition("  ")[0]
        for v in (here / "checks.sha256").read_text(encoding="utf-8").splitlines()
        if v.partition("  ")[2] == item
    ]
    if values != [sha256(blob).hexdigest()] or path.suffix.lower() != ".html":
        raise ValueError
    with path.open("xb") as file:
        file.write(blob)


def main(args=None):
    p = argparse.ArgumentParser(prog="vkr.py us", description=__doc__)
    p.add_argument("--report", required=True, type=Path, help="новый файл .html")
    opts = p.parse_args(args)
    try:
        save(opts.report)
    except FileExistsError:
        print("STOP - файл уже существует", file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print(
            "STOP - проверьте версию R220 и путь к новому файлу .html", file=sys.stderr
        )
        return 2
    print("Сохранен отчет США, откройте файл в браузере")
    return 0
