"""Собери и проверь R22 поверх закрепленного архива R21."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from urllib.parse import unquote, urlparse
import importlib.util
import json
import subprocess
import sys


HERE = Path(__file__).resolve().parent
BUILD = "checks/r22_build"
OVERLAY = "checks/post_r22"
INSTRUCTIONS = ("README.md", "EXTERNAL.md", "manifest.json", "package.py")


def supporting_tools():
    folder = HERE.parent / ("r21_build" if HERE.parent.name == "checks" else "r21")
    spec = importlib.util.spec_from_file_location("vkr_r21_builder", folder / "package.py")
    r21 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(r21)
    _, _, renderer, source, archive = r21.r20_tools().tools()
    renderer.OVERLAY = OVERLAY
    renderer.LAYERS = ("checks/post_r21", "checks/post_r20", "m08", *renderer.LAYERS)
    return renderer, source, archive


def build(base, repository, output, manifest):
    if base.resolve() == output.resolve():
        raise ValueError("Для R22 нужен отдельный путь")
    renderer, source, archive = supporting_tools()
    payload = archive.read_base(base, manifest["base_archive"])
    additions = {}
    for path, digest in manifest["source_files"].items():
        data = source.source(repository, path, digest)
        if path.endswith(".md"):
            additions[f"{BUILD}/original/{path}"] = data
            data = renderer.render_markdown(data.decode(), path, manifest, payload, archive).encode()
        additions[f"{OVERLAY}/{path}"] = data
    for name in INSTRUCTIONS:
        additions[f"{BUILD}/{name}"] = (HERE / name).read_bytes()
    assert not payload.keys() & additions.keys()
    payload.update(additions)
    notes = {
        "README.md": f"[Доказательства и повтор R22]({BUILD}/README.md)",
        "STAGE_UPDATE.md": f"[Текущий статус этапов]({OVERLAY}/research/submission/STAGE_UPDATE.md)",
        "EXTERNAL_INPUTS.md": f"[Внешние входы R22]({BUILD}/EXTERNAL.md)",
    }
    for name, note in notes.items():
        current = f"# Редакция R22 от 30 ноября 2026 года\n\n{note}\n\n"
        payload[name] = current.encode() + payload[name]
    archive.write_archive(output, payload)
    print(f"{len(payload)} файлов, SHA-256 {sha256(output.read_bytes()).hexdigest()}")


def verify(root, manifest, broker_pdf, farmers):
    renderer, source, archive = supporting_tools()
    subprocess.run([sys.executable, "-B", "checks/r21_build/package.py", "verify"], cwd=root, check=True)
    inherited = {path.relative_to(root).as_posix() for layer in renderer.LAYERS
                 for path in (root / layer).rglob("*") if path.is_file()}
    docs = []
    for path, digest in manifest["source_files"].items():
        target = root / OVERLAY / path
        if path.endswith(".md"):
            original = source.source(HERE / "original", path, digest)
            expected = renderer.render_markdown(original.decode(), path, manifest, inherited, archive).encode()
            assert target.read_bytes() == expected, path
            docs.append(target)
        else:
            source.source(root / OVERLAY, path, digest)
    for document in docs:
        for match in archive.LINK.finditer(document.read_text(encoding="utf-8")):
            link = urlparse(match.group(1))
            if not link.scheme and link.path:
                target = (document.parent / unquote(link.path)).resolve()
                assert target.is_relative_to(root) and target.exists(), (document, target)
    workspace = root / OVERLAY
    terminal = "research.completion.s01_terminal_boundary.audit"
    broker = "research.completion.s01_klg_broker.audit"
    statutory = "research.s04_cash_continuity.statutory_witnesses.audit"
    subprocess.run([sys.executable, "-B", "-m", terminal], cwd=workspace, check=True)
    broker_args = ["--raw", str(broker_pdf.resolve())] if broker_pdf else []
    subprocess.run([sys.executable, "-B", "-m", broker, *broker_args], cwd=workspace, check=True)
    if farmers:
        subprocess.run([sys.executable, "-B", "-m", statutory, "--raw", str(farmers.resolve()), "--check"],
                       cwd=workspace, check=True)
    print(f"R22 - {len(manifest['source_files'])} исходников на {manifest['source_revision'][:7]}")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    builder = commands.add_parser("build")
    builder.add_argument("--base-zip", type=Path, required=True)
    builder.add_argument("--repo-root", type=Path, required=True)
    builder.add_argument("--output", type=Path, required=True)
    verifier = commands.add_parser("verify")
    verifier.add_argument("--broker-pdf", type=Path)
    verifier.add_argument("--farmers", type=Path)
    args = parser.parse_args()
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    if args.command == "build":
        build(args.base_zip, args.repo_root.resolve(), args.output, manifest)
    else:
        verify(HERE.parents[1], manifest, args.broker_pdf, args.farmers)
