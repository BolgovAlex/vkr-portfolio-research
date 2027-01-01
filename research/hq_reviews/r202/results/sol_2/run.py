import json
import sys
from pathlib import Path


HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]


def main(argv):
    try:
        if len(argv) != 2:
            raise ValueError("STOP")
        root, out = (Path(arg).resolve() for arg in argv)
        if root != HERE.parents[5] or out == root or root in out.parents or out.exists():
            raise ValueError("STOP")

        from api import study

        payload = json.dumps({"result": study()}, ensure_ascii=False, indent=2, sort_keys=True)
        out.mkdir()
        pending = out / ".summary.tmp"
        pending.write_text(payload + "\n", encoding="utf-8")
        pending.rename(out / "summary.json")
    except FileNotFoundError:
        print("UNKNOWN")
        return 2
    except ValueError as exc:
        if str(exc).split(" ", 1)[0] == "UNKNOWN":
            print("UNKNOWN")
            return 2
        print("STOP")
        return 1
    except Exception:
        print("STOP")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
