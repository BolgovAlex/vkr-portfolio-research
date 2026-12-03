"""Сборка R31 поверх проверенного архива R30 по манифесту."""

from argparse import ArgumentParser
import importlib.util
import json
from pathlib import Path
import posixpath
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote


HERE = Path(__file__).resolve().parent
BUILD = "checks/r31_build"
OVERLAY = "checks/post_r31"
MANUSCRIPT = "research/submission/M09_MANUSCRIPT.md"
GUIDE = f"{BUILD}/README.md"
BUILD_FILES = ("package.py", "manifest.json", "link_targets.json", "README.md")
S09 = "research/s09_conditional_path_2020/joint_market_access_sensitivity"
FAMILY = "research/algorithm_growth/annual_joint_caps/information_series/family_composition"
FRACTIONAL = "research/algorithm_growth/conditional_execution/fractional_cell"
MARKET = "research/algorithm_growth/annual_market_marks"
NASDAQ = f"{MARKET}/dec03_nocp_reconciliation"
CTA = f"{MARKET}/dec03_cta_reconciliation"
PRIOR_NOCP = f"checks/post_r27/{MARKET}/NOCP_DEC01_2026_SOURCE.zip"


def previous():
    sibling = "r30_build" if HERE.parent.name == "checks" else "r30"
    spec = importlib.util.spec_from_file_location("vkr_r30_builder", HERE.parent / sibling / "package.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tools():
    r30 = previous()
    r29 = r30.previous()
    r28 = r29.previous()
    helper, archive, layers = r28.helpers()
    return r28, helper, archive, (OVERLAY, r30.OVERLAY, r29.OVERLAY, *layers)


def original_path(name):
    return f"{BUILD}/original/{name}" if name.endswith(".md") else f"{OVERLAY}/{name}"


def rebase_source(text, name, destination, manifest, known, loaded, archive_links):
    r28, helper, archive, layers = loaded

    def replace(match):
        target, separator, fragment = match.group(1).partition("#")
        local = unquote(target.removeprefix("<").removesuffix(">"))
        filename = posixpath.basename(local)
        if local.startswith("/") and filename in manifest["external"]:
            member = f"{BUILD}/inputs/{filename}"
            relative = posixpath.relpath(member, posixpath.dirname(destination) or ".")
            return f"]({quote(relative)}{separator}{fragment})"
        return r28.rebase_links(match.group(0), name, destination, manifest, known, layers,
                                archive.REPOSITORY, helper, archive_links)

    return helper.LINK.sub(replace, text)


def assemble(base, repository, external, pdf, manifest, loaded):
    r28, helper, archive, _ = loaded
    payload = archive.read_base(base, manifest["base_archive"])
    known = payload.keys() | {f"{OVERLAY}/{name}" for name in manifest["sources"]}
    target_map = json.loads((HERE / "link_targets.json").read_bytes())
    archive_links = set(target_map["archive"]) | target_map["repository"].keys()
    for name, fingerprint in manifest["sources"].items():
        if not helper.safe_relative(name):
            raise ValueError(f"Некорректный исходный путь: {name}")
        source = helper.checked_file(repository / name, fingerprint)
        destination = f"{OVERLAY}/{name}"
        front = helper.FRONT.get(name)
        if name.endswith(".md"):
            payload[original_path(name)] = source
            for path in filter(None, (destination, front)):
                rebased = rebase_source(source.decode(), name, path, manifest, known, loaded, archive_links)
                payload[path] = rebased.encode()
        else:
            payload[destination] = source
            if front:
                payload[front] = source
    for name, fingerprint in manifest["external"].items():
        if not helper.safe_relative(name) or "/" in name:
            raise ValueError(f"Некорректное имя внешнего входа: {name}")
        payload[f"{BUILD}/inputs/{name}"] = helper.checked_file(external / name, fingerprint)
    payload.update(r28.abstracts(payload[original_path(MANUSCRIPT)].decode()))
    payload["VKR.pdf"] = helper.checked_file(pdf, manifest["pdf"]["sha256"])
    for name in BUILD_FILES:
        payload[f"{BUILD}/{name}"] = (HERE / name).read_bytes()
    summary = (
        "# Комплект ВКР R31\n\n"
        "[Рукопись PDF](VKR.pdf), [слайды защиты](defense/VKR_DEFENSE.pptx), "
        "[ответы комиссии](defense/DEFENSE_QA.md)\n\n"
        f"[Состав R31 и команды повтора]({GUIDE})\n\n"
        "## История комплекта\n\n"
    )
    payload["README.md"] = summary.encode() + payload["README.md"]
    payload["STAGE_UPDATE.md"] = (
        f"# Срез R31\n\n[Текущая приемка]({OVERLAY}/research/submission/STAGE_UPDATE.md)\n\n".encode()
        + payload["STAGE_UPDATE.md"]
    )
    return payload


def verify(root, manifest, loaded):
    from pypdf import PdfReader

    r28, helper, archive, _ = loaded
    index = (root / "SHA256SUMS").read_text().splitlines()
    sums = dict(line.split("  ", 1)[::-1] for line in index)
    actual = {file.relative_to(root).as_posix() for file in root.rglob("*") if file.is_file()}
    if len(index) != len(sums) or actual != sums.keys() | {"SHA256SUMS"}:
        raise ValueError("Состав распаковки отличается от SHA256SUMS")
    for name, digest in sums.items():
        if not helper.safe_relative(name) or not (root / name).resolve().is_relative_to(root):
            raise ValueError(f"Некорректный путь: {name}")
        helper.checked_file(root / name, digest)
    expected = {original_path(name): value for name, value in manifest["sources"].items()}
    expected.update({f"{BUILD}/inputs/{name}": value for name, value in manifest["external"].items()})
    expected.update(manifest["preserved_members"])
    expected["defense/VKR_DEFENSE.pptx"] = expected[f"{OVERLAY}/research/submission/defense/VKR_DEFENSE.pptx"]
    expected["VKR.pdf"] = manifest["pdf"]["sha256"]
    if any(sums.get(name) != digest for name, digest in expected.items()):
        raise ValueError("Файл отличается от манифеста R31")
    annotations = r28.abstracts((root / original_path(MANUSCRIPT)).read_text())
    if any((root / name).read_bytes() != body for name, body in annotations.items()):
        raise ValueError("Аннотации отличаются от исходной рукописи")

    pages = PdfReader(root / "VKR.pdf").pages
    text = " ".join(" ".join(page.extract_text().split()) for page in pages)
    links = {ref.get_object().get("/A", {}).get("/URI") for page in pages for ref in page.get("/Annots", [])}
    project_links = {link for link in links if link and link.startswith(archive.REPOSITORY + "/")}
    if len(pages) != manifest["pdf"]["pages"] or any(mark not in text for mark in manifest["pdf"]["markers"]):
        raise ValueError("В PDF отсутствует численное свидетельство или раздел")
    if project_links != set(manifest["pdf"]["repository_links"]):
        raise ValueError("Цели ссылок PDF отличаются от манифеста")
    rendered = [f"{OVERLAY}/{name}" for name in manifest["sources"] if name.endswith(".md")]
    for name in ("README.md", "M09_MANUSCRIPT.md", "defense/DEFENSE_QA.md", GUIDE, *rendered):
        for match in helper.LINK.finditer((root / name).read_text()):
            link = match.group(1).partition("#")[0]
            if link and not link.startswith("mailto:") and "://" not in link:
                local = (root / name).parent / unquote(link)
                if not local.resolve().is_relative_to(root) or not local.exists():
                    raise ValueError(f"Ссылка не разрешается: {name}, {link}")
    print(json.dumps({"files_verified": len(sums), "pdf_pages": len(pages),
                      "repository_links": len(project_links)}))


def verify_research(root, manifest):
    with TemporaryDirectory(prefix="vkr-r31-research-") as temporary:
        replay = Path(temporary)
        mapping = {name: original_path(name) for name in manifest["sources"]}
        mapping.update(manifest["replay_base_members"])
        for name, member in mapping.items():
            target = replay / name
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(root / member, target)
        inputs = root / BUILD / "inputs"
        commands = [
            (f"{S09}/run.py", "--check"),
            (f"{S09}/verify_independent.py", str(replay)),
            (f"{FAMILY}/run.py", "--check"),
            (f"{FAMILY}/verify_independent.py", str(replay)),
            (f"{FRACTIONAL}/run.py", "--check"),
            (f"{FRACTIONAL}/verify_independent.py", str(replay / FRACTIONAL)),
            (f"{NASDAQ}/check.py", "--archive", str(inputs / "VKR_S08_NOCP_DEC03_PROBE.zip")),
            (f"{NASDAQ}/audit.py", "--archive", str(inputs / "VKR_S08_DAILY_HIST_DEC03.zip"), "--check"),
            (f"{CTA}/audit.py", "--sources-zip", str(inputs / "VKR_S08_DEC03_CTA_IBM_2026-12-03.zip"), "--check"),
            (f"{CTA}/verify_independent.py", str(replay), str(inputs),
             "--prior-nocp", str(root / PRIOR_NOCP), "--check", f"{CTA}/independent_result.json"),
        ]
        receipts = {
            f"{S09}/verify_independent.py": f"{S09}/independent_result.txt",
            f"{FAMILY}/verify_independent.py": f"{FAMILY}/independent_result.json",
            f"{FRACTIONAL}/verify_independent.py": f"{FRACTIONAL}/independent_result.txt",
        }
        for cmd in commands:
            output = subprocess.check_output([sys.executable, "-B", *cmd], cwd=replay)
            if cmd[0] in receipts and output != (replay / receipts[cmd[0]]).read_bytes():
                raise ValueError(f"Изменилась независимая квитанция: {cmd[0]}")
            print(f"Повторено {cmd[0]}")


def main():
    if not __debug__:
        raise SystemExit("Для проверок требуется Python без -O")
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    for name in ("base-zip", "repo-root", "external-dir", "pdf", "output"):
        build.add_argument(f"--{name}", type=Path, required=True)
    check = commands.add_parser("verify")
    check.add_argument("--root", type=Path, default=HERE.parents[1])
    check.add_argument("--research", action="store_true")
    args = parser.parse_args()
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    loaded = tools()
    if args.command == "verify":
        verify(args.root.resolve(), manifest, loaded)
        if args.research:
            verify_research(args.root.resolve(), manifest)
        return
    if args.output.exists():
        raise ValueError(f"Файл уже существует: {args.output}")
    payload = assemble(args.base_zip, args.repo_root, args.external_dir, args.pdf, manifest, loaded)
    _, helper, archive, _ = loaded
    archive.write_archive(args.output, payload)
    print(json.dumps({"files_including_index": len(payload), "sha256": helper.sha256(args.output.read_bytes())}))


if __name__ == "__main__":
    main()
