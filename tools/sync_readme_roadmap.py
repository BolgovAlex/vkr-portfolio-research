"""Keep the README roadmap table identical to the canonical Markdown plan."""
from pathlib import Path
import argparse

ROOT=Path(__file__).resolve().parents[1]
START='<!-- roadmap-summary:start -->'
END='<!-- roadmap-summary:end -->'


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--check',action='store_true');args=parser.parse_args()
    canonical=(ROOT/'ROADMAP.md').read_text(encoding='utf8')
    current=(ROOT/'README.md').read_text(encoding='utf8')
    table=canonical.split(START,1)[1].split(END,1)[0]
    before,tail=current.split(START,1);_,after=tail.split(END,1)
    updated=before+START+table+END+after
    if args.check:
        if updated!=current:raise SystemExit('README roadmap differs from ROADMAP.md')
        print('README roadmap matches canonical Markdown');return
    (ROOT/'README.md').write_text(updated,encoding='utf8')


if __name__=='__main__':main()
