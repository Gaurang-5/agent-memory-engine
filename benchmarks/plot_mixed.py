#!/usr/bin/env python3
"""Plot throughput and p95 request latency from the mixed workload benchmark."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import StrMethodFormatter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, default=Path('benchmarks/results-mixed.json'))
    parser.add_argument('--output', type=Path, default=Path('benchmarks/mixed-load.png'))
    args = parser.parse_args()
    report = json.loads(args.report.read_text())
    rows = report['results']
    clients = sorted({row['clients'] for row in rows})
    positions = range(len(clients))
    fig, (throughput, search, write) = plt.subplots(1, 3, figsize=(12, 5))

    for persistent, color, label, offset in ((False, '#0072B2', 'Persistence off', -.18),
                                             (True, '#D55E00', 'Persistence on', .18)):
        series = sorted((row for row in rows if row['persistence'] == persistent),
                        key=lambda row: row['clients'])
        if [row['clients'] for row in series] != clients:
            raise ValueError(f'Expected one measurement per client count for {label}')
        x = [pos + offset for pos in positions]
        style = dict(width=.33, color=color, label=label, zorder=2)
        throughput.bar(x, [row['ops_per_sec'] for row in series], **style)
        search.bar(x, [row['search']['p95_ms'] for row in series], **style)
        write.bar(x, [row['write']['p95_ms'] for row in series], **style)

    for axis, title, unit in ((throughput, 'Throughput', 'Operations per second'),
                              (search, 'Search latency (p95)', 'Milliseconds'),
                              (write, 'Write latency (p95)', 'Milliseconds')):
        axis.set_title(title, loc='left', fontsize=12, weight='semibold', pad=12)
        axis.set_xticks(list(positions), [str(n) for n in clients])
        axis.set_xlabel('Concurrent clients')
        axis.set_ylabel(unit)
        axis.spines[['top', 'right']].set_visible(False)
        axis.grid(axis='y', alpha=.23, zorder=0)
    throughput.yaxis.set_major_formatter(StrMethodFormatter('{x:,.0f}'))
    max_latency = max(search.get_ylim()[1], write.get_ylim()[1])
    for axis in (search, write):
        axis.set_ylim(0, max_latency)

    fig.suptitle('Concurrent memory searches and writes', x=.075, ha='left', y=.97,
                 fontsize=17, weight='semibold')
    workload = report['workload']
    fig.text(.075, .865, f"{workload['records']:,} synthetic memories   |   "
             f"90% searches, 10% writes   |   HNSW ef={workload['ef']}",
             fontsize=10, color='#46505b')
    handles, labels = throughput.get_legend_handles_labels()
    fig.legend(handles, labels, loc='lower center', ncol=2, frameon=False,
               bbox_to_anchor=(.5, .02))
    fig.subplots_adjust(left=.075, right=.98, bottom=.24, top=.73, wspace=.35)
    fig.savefig(args.output, dpi=160, facecolor='white')
    plt.close(fig)


if __name__ == '__main__':
    main()
