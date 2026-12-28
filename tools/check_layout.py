"""Проверить относительные пути в указателях по индексу Git без чтения архивов."""
from pathlib import Path, PurePosixPath
import posixpath
import re
import subprocess
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
GUIDES = (
    "README.md", "AGENTS.md", "ROADMAP.md", "SETUP.md", "NOTICE.md",
    "research/README.md", "research/hq_reviews/README.md", "research/stages/README.md",
    "research/dividends/README.md", "research/mop_dynamic_policy/ARTIFACT_MAP.md",
    "thesis/README.md", "docs/RULES.md", "archive/README.md",
)
LINK = re.compile(r"\]\(<?([^\s<>]+?)>?\)")


def main():
    raw = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
    files = set(raw.decode().split("\0")) - {""}
    targets = files | {str(d) for f in files for d in PurePosixPath(f).parents}
    errors = []
    guides = links = 0
    for guide in GUIDES:
        path = ROOT / guide
        if guide not in files:
            errors.append(f"{guide} отсутствует в Git")
        elif path.is_file():
            guides += 1
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for dest in LINK.findall(line):
                    url = urlsplit(dest)
                    if url.scheme or url.netloc or not url.path:
                        continue
                    links += 1
                    target = posixpath.join(posixpath.dirname(guide), unquote(url.path))
                    if posixpath.normpath(target) not in targets:
                        errors.append(f"{guide}:{number} -> {dest}")
    if any(f.startswith(".research_work/") for f in files):
        errors.append("Локальная .research_work попала в Git")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Проверено указателей в рабочей копии {guides}/{len(GUIDES)}, относительных путей {links}")


if __name__ == "__main__":
    main()
