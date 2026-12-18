"""Build the portable review subset. Python 3.10+.
python -I -B make_brief.py BASE HQ C4_EVIDENCE_DIRECTORY t2_status.csv NEW_ZIP
"""
from hashlib import sha256
from pathlib import Path
import io
import runpy
import subprocess
import sys
import tempfile
import zipfile


def main():
    if sys.version_info<(3,10) or not __debug__:
        raise RuntimeError("Use python 3.10+ without -O")
    base,hq,c4,t2,out = map(Path,sys.argv[1:])
    here = Path(__file__).resolve().parent
    verify = here/"brief_verify.py"
    if sha256(verify.read_bytes()).hexdigest()!="c9b3943319117efc45b6da3fde8b5512c8ff22bc6875ee39e79fcb5f5f6738fb":
        raise ValueError(verify.name)
    api = runpy.run_path(str(verify))
    content = {"verify.py":verify.read_bytes()}
    for name,pin in api["CONTROLS"].items():
        content[name]=api["checked"](here/name,pin)
    for name,pin in api["SOURCES"].items():
        if name.startswith("c4/"):
            f = c4/Path(name).name
        elif name==api["MONTH"]:
            f = hq/name
        elif name.startswith(api["ALLOC"]):
            f = base/name
        elif name=="t2_status.csv":
            f = t2
        else:
            raise ValueError(name)
        content[name]=api["checked"](f,pin)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,"w") as archive:
        for name,raw in sorted(content.items()):
            info = zipfile.ZipInfo(name,(2026,12,18,0,0,0))
            info.create_system=3
            info.external_attr=0o100644 << 16
            archive.writestr(info,raw)
    # Only the constant paths and already checked bytes above go into this archive.
    with tempfile.TemporaryDirectory() as work:
        with zipfile.ZipFile(buf) as archive:
            archive.extractall(work)
        subprocess.run([sys.executable,"-I","-B","verify.py"],cwd=work,check=True)
    with out.open("xb") as f:
        f.write(buf.getvalue())
    print(len(content),"files",len(buf.getvalue()),"bytes",sha256(buf.getvalue()).hexdigest())


if __name__=="__main__":
    main()
