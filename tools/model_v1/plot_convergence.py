"""Render the MLP train gradient and the separately monitored validation curves."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    run=json.loads((args.run/'run.json').read_text(encoding='utf8'))
    fig,(left,right)=plt.subplots(1,2,figsize=(10.8,4.1),layout='constrained')
    for item in run['fits']:
        year=item['year']
        kind=item['role'] if 'role' in item else item['kind']
        optimizer=json.loads((args.run/f'{year}_{kind}_optimizer.json').read_text(encoding='utf8'))
        history=optimizer['history']
        adam=next(r for r in reversed(history) if r['phase']=='adam')
        final=history[-1]
        if kind=='outer':
            left.plot([0,1],[adam['gradient_inf'],final['gradient_inf']],marker='o',alpha=.55,color='#1d67a2')
        else:
            m0=adam['validation_mse_raw']
            change=100*(final['validation_mse_raw']/m0-1)
            right.bar(str(year),change,color='#ac451d' if change>0 else '#1d67a2')
    left.set_yscale('log')
    left.axhline(1e-4,color='#333333',linestyle='--',label='Критерий стационарности')
    left.set_xticks([0,1],['Adam, 300 шагов','После L-BFGS-B'])
    left.set_ylabel('Максимальный модуль градиента')
    left.set_title('12 годовых обучений')
    left.legend(loc='upper right',fontsize=8)
    right.axhline(0,color='#333333',linewidth=.7)
    right.set_title('8 внутренних временных окон')
    right.set_ylabel('Изменение MSE после L-BFGS-B, %')
    right.tick_params(axis='x',rotation=45)
    for ax in (left,right):
        ax.grid(axis='y',alpha=.2)
        ax.set_axisbelow(True)
    fig.savefig(args.output,dpi=170)

if __name__=='__main__':
    main()
