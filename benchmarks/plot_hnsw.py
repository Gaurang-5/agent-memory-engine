#!/usr/bin/env python3
"""Render the search latency and recall chart from a saved benchmark JSON."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, default=Path('benchmarks/results-hnsw.json'))
    parser.add_argument('--output', type=Path, default=Path('benchmarks/hnsw-comparison.png'))
    args = parser.parse_args()
    report = json.loads(args.report.read_text())
    records = [row['records'] for row in report['results']]
    series = [
        row['exact_only']['search'] | row['indexed']['search']
        for row in report['results']
    ]
    fig, (latency, recall) = plt.subplots(1, 2, figsize=(10, 5))
    colors = ('#222c37', '#0072B2', '#D55E00', '#008461', '#8044a2')
    marks = ('o', 's', '^', 'D', 'P')
    for i, name in enumerate(series[0]):
        label = 'Exact scan' if name == 'exact' else name.replace('hnsw_ef', 'HNSW ef=')
        style = dict(label=label, marker=marks[i % len(marks)], color=colors[i % len(colors)],
                     markersize=6, linewidth=2, linestyle='--' if name == 'exact' else '-')
        latency.plot(records, [point[name]['p95_ms'] for point in series], **style)
        recall.plot(records, [point[name]['recall_at_5'] for point in series], **style)

    for ax, title in ((latency, '95th-percentile latency (ms)'), (recall, 'Recall against exact top 5')):
        ax.set_xscale('log')
        ax.set_xticks(records, [f'{n // 1000}k' if n >= 1000 and n % 1000 == 0 else str(n) for n in records])
        ax.set_title(title, loc='left', fontsize=12, weight='semibold', pad=12)
        ax.set_xlabel('Stored vectors')
        ax.grid(axis='y', alpha=.22)
        ax.spines[['top', 'right']].set_visible(False)
        ax.minorticks_off()
    latency.set_yscale('log')
    latency.set_ylabel('Milliseconds (log scale)')
    recall.set_ylim(0, 1.04)
    recall.yaxis.set_major_formatter(PercentFormatter(xmax=1))
    fig.suptitle('Vector search as the collection grows', x=.08, ha='left', y=.97,
                 fontsize=17, weight='semibold')
    config = report['workload']
    fig.text(.08, .87, f"{config['dimensions']}D synthetic vectors  |  {config['queries_per_setting']} held-out queries per setting"
             f"  |  {report['environment']['cpu']}", fontsize=10, color='#46505b')
    handles, labels = latency.get_legend_handles_labels()
    fig.legend(handles, labels, loc='lower center', ncol=min(5, len(labels)), frameon=False,
               bbox_to_anchor=(.5, .015))
    fig.subplots_adjust(left=.08, right=.97, bottom=.23, top=.73, wspace=.28)
    fig.savefig(args.output, dpi=160, facecolor='white')
    plt.close(fig)


if __name__ == '__main__':
    main()
