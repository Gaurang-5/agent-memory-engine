#!/usr/bin/env python3
"""Compare exact and HNSW search over identical synthetic memory records on localhost."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
import statistics
import struct
import subprocess
import time

from memory_engine import Client
from memory_engine.local_server import local_server

NAMESPACE = 'bench:memories'
TOP_K = 5
# Fixed construction settings in src/hnsw_index.cpp for this engine revision.
HNSW_BUILD = {'backend': 'hnswlib 0.8.0', 'M': 16, 'ef_construction': 100, 'graph_seed': 100}


def embeddings(count, dimensions, seed):
    rng = random.Random(seed)
    for _ in range(count):
        coordinates = [rng.uniform(-1.0, 1.0) for _ in range(dimensions)]
        norm = math.sqrt(sum(x * x for x in coordinates))
        yield [x / norm for x in coordinates]


def rss_mib(pid):
    # Linux and macOS ps report this column in KiB. Only measure the server.
    raw = subprocess.check_output(['ps', '-o', 'rss=', '-p', str(pid)], text=True)
    return round(int(raw.strip()) / 1024, 3)


def environment(server):
    binary = Path(server).resolve()
    cache = binary.parent / 'CMakeCache.txt'
    build = {}
    if cache.exists():
        for line in cache.read_text().splitlines():
            if line.startswith(('CMAKE_BUILD_TYPE:', 'ENABLE_SANITIZERS:')):
                name, value = line.split('=', 1)
                build[name.split(':')[0]] = value
    flags_file = binary.parent / 'CMakeFiles' / 'server.dir' / 'flags.make'
    if flags_file.exists():
        build['cxx_flags'] = next((line.partition('=')[2].strip() for line in
                                   flags_file.read_text().splitlines() if line.startswith('CXX_FLAGS =')), None)
    cpu = platform.machine()
    if platform.system() == 'Darwin':
        cpu = subprocess.check_output(['sysctl', '-n', 'machdep.cpu.brand_string'], text=True).strip()
    elif Path('/proc/cpuinfo').is_file():
        for line in Path('/proc/cpuinfo').read_text().splitlines():
            if line.startswith('model name'):
                cpu = line.partition(':')[2].strip()
                break
    return {'os': platform.system(), 'os_release': platform.release(), 'architecture': platform.machine(),
            'cpu': cpu, 'logical_cpus': os.cpu_count(), 'python': platform.python_version(),
            'cmake': build, 'server_sha256': hashlib.sha256(binary.read_bytes()).hexdigest()}


def measure(args, records, queries, size, indexed, truth=None):
    flags = ['--idle-ms', '600000']
    if indexed:
        flags.append('--hnsw')
    searches = {f'hnsw_ef{ef}': {'mode': 'hnsw', 'ef': ef} for ef in args.ef} if indexed else {'exact': {}}
    with local_server(args.server, extra_args=flags) as (port, process), Client(port=port, timeout=120) as client:
        start_rss = rss_mib(process.pid)
        started = time.perf_counter()
        for i in range(size):
            key = f'memory:{i:08d}'
            added = client.execute('vset', key, NAMESPACE, records[i], key, -1)
            if added != 1:
                raise RuntimeError(f'unexpected VSET response for {key}: {added!r}')
            if (i + 1) % 25000 == 0:
                print(f'  inserted {i + 1:,}/{size:,}', flush=True)
        load_seconds = time.perf_counter() - started
        loaded_rss = rss_mib(process.pid)

        for query in queries[:args.warmup]:
            for kwargs in searches.values():
                client.vector_search(NAMESPACE, query, k=TOP_K, **kwargs)

        latency = {name: [] for name in searches}
        overlaps = {name: [] for name in searches}
        exact_top = []
        rng = random.Random(args.seed + 3)
        for i, query in enumerate(queries[args.warmup:]):
            order = list(searches)
            rng.shuffle(order)
            for name in order:
                started = time.perf_counter_ns()
                hits = client.vector_search(NAMESPACE, query, k=TOP_K, **searches[name])
                elapsed_ms = (time.perf_counter_ns() - started) / 1e6
                keys = {h.key for h in hits}
                if len(keys) != len(hits) or (not indexed and len(keys) != TOP_K):
                    raise RuntimeError(f'unexpected {name} result count at query {i}')
                if indexed:
                    overlaps[name].append(len(keys & truth[i]))
                else:
                    exact_top.append(keys)
                latency[name].append(elapsed_ms)

        results = {}
        for name, values in latency.items():
            results[name] = {
                'p50_ms': statistics.median(values),
                'p95_ms': sorted(values)[math.ceil(0.95 * len(values)) - 1],
                'recall_at_5': sum(overlaps[name]) / (args.queries * TOP_K) if indexed else 1.0,
            }
        report = {'load_seconds': load_seconds, 'server_rss_empty_mib': start_rss,
                  'server_rss_loaded_mib': loaded_rss, 'server_rss_after_queries_mib': rss_mib(process.pid),
                  'search': results}
        return report, exact_top


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', default='./build/server')
    parser.add_argument('--sizes', nargs='+', type=int, default=[1000, 10000, 100000])
    parser.add_argument('--dimensions', type=int, default=64)
    parser.add_argument('--queries', type=int, default=200)
    parser.add_argument('--warmup', type=int, default=20)
    parser.add_argument('--ef', nargs='+', type=int, default=[32, 128, 256, 1024])
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--output', type=Path, default=Path('benchmarks/results-hnsw.json'))
    args = parser.parse_args()
    if min(args.sizes) < TOP_K or args.queries < 1 or args.warmup < 0 or not 1 <= args.dimensions <= 4096:
        parser.error('require size >= 5, queries >= 1, warmup >= 0 and dimensions between 1 and 4096')
    if min(args.ef) < TOP_K or max(args.ef) > 4096:
        parser.error('ef must be between 5 and 4096')
    fmt = struct.Struct(f'<{args.dimensions}f')
    records = [fmt.pack(*row) for row in embeddings(max(args.sizes), args.dimensions, args.seed)]
    queries = list(embeddings(args.queries + args.warmup, args.dimensions, args.seed + 1))
    report = {
        'environment': environment(args.server),
        'workload': {
            'distribution': 'synthetic, independent uniform [-1,1] coordinates, L2-normalized; float32 on wire',
            'dimensions': args.dimensions, 'record_seed': args.seed, 'query_seed': args.seed + 1,
            'sizes': sorted(set(args.sizes)), 'queries_per_setting': args.queries,
            'warmup_queries_per_setting': args.warmup, 'top_k': TOP_K, 'ef_search': list(dict.fromkeys(args.ef)),
            'hnsw_build': HNSW_BUILD,
            'namespace_count': 1, 'client_count': 1, 'persistence': False,
        },
        'method': {
            'corpus': 'Each size uses a prefix of one corpus. Each record has a distinct ID, its embedding, and the ID as payload.',
            'runs': 'One fresh exact-only server then one fresh HNSW-enabled server at each size; identical insertion order.',
            'load_seconds': 'Sequential acknowledged inserts over TCP, including index maintenance when enabled. Corpus generation excluded.',
            'latency': 'Python vector_search request/response over TCP, including serialization and decoding. Warmups excluded. HNSW ef order shuffled per query.',
            'recall': 'Mean fraction of five exact-search keys recovered for the same held-out query. Exact search is the reference.',
            'rss': 'Server resident memory snapshots from ps, in MiB. Includes allocator and server overhead; excludes client memory.',
            'scope': 'One run per size on one machine; no model inference, disk sync, concurrency, or natural-language quality measurement.',
        },
        'results': [],
    }
    for size in report['workload']['sizes']:
        print(f'{size:,} records | exact-only server', flush=True)
        exact, truth = measure(args, records, queries, size, False)
        print(f'{size:,} records | HNSW server', flush=True)
        hnsw, _ = measure(args, records, queries, size, True, truth)
        row = {'records': size, 'exact_only': exact, 'indexed': hnsw}
        report['results'].append(row)
        print(json.dumps(row), flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(f'Wrote {args.output}')


if __name__ == '__main__':
    main()
