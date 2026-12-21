"""На macOS выдаем процессу доступ к одному сигналу и пустому каталогу вывода"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
CODE = ("common.py", "proof.py", "scenarios.py", "search.py", "run.py", "inputs.json")


def launch(source, destination, probe_only=False):
    source, destination = source.resolve(), destination.resolve()
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        base = Path(tmp).resolve()
        code, inp, box = base/"code", base/"input", base/"write"
        code.mkdir()
        box.mkdir()
        for name in CODE:
            shutil.copyfile(ROOT/name, code/name)
        shutil.copytree(source, inp, symlinks=True)
        allowed = [Path(sys.base_prefix).resolve(), code, inp, box]
        rules = " ".join("(subpath "+json.dumps(str(p))+")" for p in allowed)
        profile = f"""(version 1)
(deny default)
(import "dyld-support.sb")
(allow process-exec sysctl-read file-read-metadata)
(allow file-read* (subpath "/System/Library") (subpath "/usr/lib") (subpath "/dev")
       (subpath "/private/var/db/timezone") {rules})
(allow file-write* (subpath {json.dumps(str(box))}))
"""
        cmd = ["/usr/bin/sandbox-exec", "-p", profile, str(Path(sys.executable).resolve()), "-I", "-B"]
        # Проверяем отказ по существующим путям вне копии, включая сам исходный сигнал
        forbidden = [str(ROOT/"run.py")]+[str(p) for p in sorted(source.parent.glob("*/state.csv"))]
        probe = """from pathlib import Path
import sys
for p in sys.argv[1:]:
    try: Path(p).read_bytes()
    except PermissionError: continue
    raise RuntimeError('unexpected access '+p)
sys.path.insert(0, str(Path.cwd()))
from scenarios import load
"""
        probe += "print('isolated',load(Path('../input'))[0], 'denied',len(sys.argv)-1,flush=True)"
        subprocess.run(cmd+["-c", probe, *forbidden], cwd=code, env={}, check=True)
        if probe_only:
            return 0
        result = subprocess.run(cmd+["run.py", str(inp), str(box/"output")], cwd=code, env={})
        if (box/"output").exists():
            (box/"output").rename(destination)
        return result.returncode


if __name__ == "__main__":
    sys.exit(launch(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:] == ["--probe"]))
