"""Сборка и независимый повтор исследовательского комплекта ВКР R29."""

from argparse import ArgumentParser
import importlib.util
import json
from pathlib import Path
from shutil import copyfile, copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote


HERE = Path(__file__).resolve().parent
BUILD = "checks/r29_build"
OVERLAY = "checks/post_r29"
JOINT_CAPS = "research/algorithm_growth/annual_joint_caps"
INFORMATION = f"{JOINT_CAPS}/information_series"
MARKET_MARKS = "research/algorithm_growth/annual_market_marks"
ANNUAL = "research/algorithm_growth/auction_execution_holdout/protocol.json"
S09 = "research/s09_conditional_path_2020"
MANUSCRIPT = "research/submission/M09_MANUSCRIPT.md"


def previous():
    sibling = "r28_build" if HERE.parent.name == "checks" else "r28"
    spec = importlib.util.spec_from_file_location("vkr_r28_builder", HERE.parent / sibling / "package.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(base, repository, pdf, output, manifest):
    if output.exists():
        raise ValueError(f"Выходной архив уже существует: {output}")
    r28 = previous()
    helper, archive, earlier_layers = r28.helpers()
    layers = (OVERLAY, *earlier_layers)
    payload = archive.read_base(base, manifest["base_archive"])
    known = payload.keys() | {f"{OVERLAY}/{name}" for name in manifest["sources"]}
    targets = json.loads((HERE / "link_targets.json").read_bytes())
    archive_links = set(targets["archive"]) | targets["repository"].keys()
    for name, fingerprint in manifest["sources"].items():
        if not helper.safe_relative(name):
            raise ValueError(f"Некорректный исходный путь: {name}")
        source = helper.checked_file(repository / name, fingerprint)
        destination = f"{OVERLAY}/{name}"
        front = helper.FRONT.get(name)
        if name.endswith(".md"):
            payload[f"{BUILD}/original/{name}"] = source
            for path in filter(None, (destination, front)):
                text = r28.rebase_links(source.decode(), name, path, manifest, known, layers,
                                        archive.REPOSITORY, helper, archive_links)
                payload[path] = text.encode()
        else:
            payload[destination] = source
            if front:
                payload[front] = source
    payload.update(r28.abstracts(payload[f"{BUILD}/original/{MANUSCRIPT}"].decode()))
    payload["VKR.pdf"] = helper.checked_file(pdf, manifest["pdf"]["sha256"])
    for name in ("manifest.json", "package.py", "link_targets.json", "README.md"):
        payload[f"{BUILD}/{name}"] = (HERE / name).read_bytes()
    for name, link in (("README.md", f"{BUILD}/README.md"),
                       ("STAGE_UPDATE.md", f"{OVERLAY}/research/submission/STAGE_UPDATE.md")):
        payload[name] = f"# Редакция R29\n\n[Изменения и проверка]({link})\n\n".encode() + payload[name]
    archive.write_archive(output, payload)
    print(json.dumps({"files_including_index": len(payload), "sha256": helper.sha256(output.read_bytes())}))


def verify(root, manifest):
    from pypdf import PdfReader

    r28 = previous()
    helper, archive, _ = r28.helpers()
    lines = (root / "SHA256SUMS").read_text().splitlines()
    sums = dict(line.split("  ", 1)[::-1] for line in lines)
    actual = {f.relative_to(root).as_posix() for f in root.rglob("*") if f.is_file()}
    if len(lines) != len(sums) or actual != sums.keys() | {"SHA256SUMS"}:
        raise ValueError("Состав распаковки отличается от SHA256SUMS")
    for name, digest in sums.items():
        if not helper.safe_relative(name):
            raise ValueError(f"Некорректный путь: {name}")
        helper.checked_file(root / name, digest)
    for name, digest in manifest["sources"].items():
        archived = f"{BUILD}/original/{name}" if name.endswith(".md") else f"{OVERLAY}/{name}"
        if sums[archived] != digest:
            raise ValueError(f"Отличается исходник: {name}")
    for name, digest in manifest["preserved_members"].items():
        if sums[name] != digest:
            raise ValueError(f"Отличается сохраненный файл R28: {name}")
    for name, body in r28.abstracts((root / BUILD / "original" / MANUSCRIPT).read_text()).items():
        if (root / name).read_bytes() != body:
            raise ValueError(f"Отличается аннотация: {name}")
    if sums["defense/VKR_DEFENSE.pptx"] != manifest["sources"]["research/submission/defense/VKR_DEFENSE.pptx"]:
        raise ValueError("Слайды защиты отличаются от принятого исходника")
    if sums["VKR.pdf"] != manifest["pdf"]["sha256"]:
        raise ValueError("Отличается принятый PDF")
    pages = PdfReader(root / "VKR.pdf").pages
    words = " ".join(" ".join(page.extract_text().split()) for page in pages)
    if len(pages) != manifest["pdf"]["pages"] or not all(mark in words for mark in manifest["pdf"]["markers"]):
        raise ValueError("В PDF не хватает численного свидетельства или раздела")
    links = {ref.get_object().get("/A", {}).get("/URI") for page in pages for ref in page.get("/Annots", [])}
    project_links = {link for link in links if link and link.startswith(archive.REPOSITORY + "/")}
    if project_links != set(manifest["pdf"]["repository_links"]):
        raise ValueError("Цели ссылок PDF отличаются от манифеста")
    for name in ("M09_MANUSCRIPT.md", "defense/DEFENSE_QA.md", f"{BUILD}/README.md"):
        for match in helper.LINK.finditer((root / name).read_text()):
            link = match.group(1).partition("#")[0]
            if link and not link.startswith("mailto:") and "://" not in link:
                local = (root / Path(name).parent / unquote(link)).resolve()
                if not local.is_relative_to(root) or not local.is_file():
                    raise ValueError(f"Ссылка не разрешается: {name}, {link}")
    print(json.dumps({"files_verified": len(sums), "pdf_pages": len(pages), "repository_links": len(project_links)}))


def verify_research(root):
    previous().verify_research(root)
    with TemporaryDirectory(prefix="vkr-r29-research-") as folder:
        replay = Path(folder)
        copytree(root / OVERLAY / "research", replay / "research")
        copytree(root / "checks/annual_joint_caps", replay / JOINT_CAPS, dirs_exist_ok=True)
        within_sign = f"{INFORMATION}/within_sign"
        copytree(root / "checks/post_r28" / within_sign, replay / within_sign, dirs_exist_ok=True)
        s09_layers = {
            "annual_forecast_pair": "checks/post_r26",
            "hp_carry_sensitivity": "checks/post_r27",
            "forecast_tail_robustness": "checks/post_r28",
        }
        for experiment, layer in s09_layers.items():
            path = f"{S09}/{experiment}"
            copytree(root / layer / path, replay / path, dirs_exist_ok=True)
        inputs = {
            f"{MARKET_MARKS}/cta_result.json": f"checks/post_r25/{MARKET_MARKS}/cta_result.json",
            ANNUAL: "evidence/auction_holdout_protocol.json",
        }
        for target, source in inputs.items():
            path = replay / target
            path.parent.mkdir(parents=True, exist_ok=True)
            copyfile(root / source, path)
        for directory in ("continuous_haircut", "branch_mass_imbalance"):
            subprocess.run([sys.executable, "-B", f"{INFORMATION}/{directory}/run.py", "--check"],
                           cwd=replay, check=True)
        for path in (f"{INFORMATION}/continuous_haircut", f"{INFORMATION}/branch_mass_imbalance",
                     f"{MARKET_MARKS}/availability_timing"):
            output = subprocess.check_output([sys.executable, "-B", f"{path}/verify_independent.py", "."], cwd=replay)
            if output != (replay / path / "independent_result.txt").read_bytes():
                raise ValueError(f"Независимый расчет отличается: {path}")
        sensitivity = f"{S09}/regime_mass_sensitivity"
        subprocess.run([sys.executable, "-B", f"{sensitivity}/run.py", "--check"], cwd=replay, check=True)
        output = subprocess.check_output([sys.executable, "-B", f"{sensitivity}/verify_independent.py"], cwd=replay)
        if output != (replay / sensitivity / "independent_result.txt").read_bytes():
            raise ValueError("Независимый расчет чувствительности S09 отличается")


def verify_spy(root, raw_archive):
    with TemporaryDirectory(prefix="vkr-r29-spy-") as folder:
        replay = Path(folder)
        path = f"{MARKET_MARKS}/spy_close_comparison"
        copytree(root / OVERLAY / path, replay / path)
        copyfile(root / "checks/post_r25" / MARKET_MARKS / "cta_result.json",
                 replay / MARKET_MARKS / "cta_result.json")
        parser = "tools/data_foundation/sources_cta_summary.py"
        (replay / parser).parent.mkdir(parents=True)
        copyfile(root / OVERLAY / parser, replay / parser)
        parameters = ["--archive", str(raw_archive)]
        subprocess.run([sys.executable, "-B", f"{path}/audit.py", *parameters, "--check"], cwd=replay, check=True)
        output = subprocess.check_output([sys.executable, "-B", f"{path}/verify_independent.py", *parameters], cwd=replay)
        if output != (replay / path / "independent_result.txt").read_bytes():
            raise ValueError("Независимый расчет SPY отличается")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Для проверок требуется Python без -O")
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    assemble = commands.add_parser("build")
    for name in ("base-zip", "repo-root", "pdf", "output"):
        assemble.add_argument(f"--{name}", type=Path, required=True)
    check = commands.add_parser("verify")
    check.add_argument("--root", type=Path, default=HERE.parents[1])
    check.add_argument("--research", action="store_true")
    check.add_argument("--cta-archive", type=Path)
    args = parser.parse_args()
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    if args.command == "build":
        build(args.base_zip, args.repo_root.resolve(), args.pdf, args.output, manifest)
    else:
        verify(args.root.resolve(), manifest)
        if args.research:
            verify_research(args.root.resolve())
        if args.cta_archive:
            verify_spy(args.root.resolve(), args.cta_archive.resolve())
