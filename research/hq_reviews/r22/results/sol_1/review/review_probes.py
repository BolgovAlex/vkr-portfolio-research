"""Подмены отделенного свидетельства без вызовов поиска."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


SETUP = """
import runpy
import sys

def guard(event, args):
    if event == "import" and str(args[0]).split(".")[0] in {"search", "numpy", "scipy"}:
        raise RuntimeError("Поиск недопустим при повторной проверке")

sys.addaudithook(guard)
entry = sys.argv[1]
sys.argv = sys.argv[1:]
runpy.run_path(entry, run_name="__main__")
"""


def invoke(tool, source, output):
    return subprocess.run([sys.executable, "-I", "-B", "-c", SETUP, str(tool), str(source), str(output)],
                          cwd=source.parent, text=True, capture_output=True, check=False)


def mutate_ranks(document):
    previous = document["ranks"][0][0]
    document["ranks"][0][0] = 0.33 if previous < 0.25 or previous > 0.5 else 0.88


def mutate_face(document):
    labels = document["cases"]["separate/exact"]["labels"]
    sid = next(sid for sid, label in labels.items() if label == "zero")
    labels[sid] = "top_buy"


def mutate_dual(document):
    document["cases"]["separate/exact"]["proof"]["risk_multiplier"] = "-1"


def omit_proof(document):
    del document["cases"]["once/binary64"]


def main():
    verifier, source, output = (Path(arg).resolve() for arg in sys.argv[1:])
    code = invoke(verifier, source, output)
    assert code.returncode == 0, (code.stdout, code.stderr)
    print(code.stdout.strip())
    probes = (("wrong_matrix", "STOP", "forecast.json", mutate_ranks),
              ("wrong_face", "STOP", "certificates.json", mutate_face),
              ("negative_dual", "STOP", "certificates.json", mutate_dual),
              ("missing_case", "UNKNOWN", "certificates.json", omit_proof))
    for label, status, file, mutation in probes:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            scratch_source, scratch_output = path / "input", path / "output"
            shutil.copytree(source, scratch_source)
            shutil.copytree(output, scratch_output)
            target = (scratch_source if file == "forecast.json" else scratch_output) / file
            doc = json.loads(target.read_bytes())
            mutation(doc)
            target.write_text(json.dumps(doc) + "\n", encoding="utf-8")
            code = invoke(verifier, scratch_source, scratch_output)
            assert code.returncode != 0 and code.stderr.startswith(status + " "), (code.stdout, code.stderr)
            assert "Traceback" not in code.stderr, code.stderr
            print(label, code.stderr.strip())
    print("PASS 4 isolated mutations, searches 0")


if __name__ == "__main__":
    main()
