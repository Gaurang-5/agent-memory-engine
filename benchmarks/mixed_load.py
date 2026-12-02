"""Run a fixed 90% search, 10% update workload against fresh local servers."""
import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import random
import statistics
import struct
import tempfile
import threading
import time

from hnsw_benchmark import HNSW_BUILD, NAMESPACE, TOP_K, embeddings, environment
from memory_engine import Client
from memory_engine.local_server import local_server

CLIENT_COUNTS = (1, 8, 32)
DIMENSIONS = 64
EF = 1024
SEED = 42


def make_workload(records, operations):
    # One update and nine searches per shuffled block. No two updates share a key.
    randomizer = random.Random(SEED + 2)
    update_targets = randomizer.sample(range(records), operations // 10)
    vectors = iter(embeddings(operations, DIMENSIONS, SEED + 1))
    blocks, expected = [], {}
    for block_number, key_id in enumerate(update_targets):
        key = f'memory:{key_id:08d}'
        payload = f'updated:{block_number}'.encode()
        expected[key] = payload
        block = [(key, next(vectors), payload)]
        block.extend((None, next(vectors), None) for _ in range(9))
        randomizer.shuffle(block)
        blocks.append(block)
    return blocks, expected


def stats(samples_ns):
    ordered = sorted(samples_ns)
    return {'count': len(ordered), 'p50_ms': statistics.median(ordered) / 1e6,
            'p95_ms': ordered[math.ceil(.95 * len(ordered)) - 1] / 1e6,
            'p99_ms': ordered[math.ceil(.99 * len(ordered)) - 1] / 1e6}


def run_queries(port, client_count, blocks):
    # All sockets are connected before the timed interval. One request in flight per client.
    with ExitStack() as connections, ThreadPoolExecutor(max_workers=client_count) as pool:
        clients = [connections.enter_context(Client(port=port, timeout=120)) for _ in range(client_count)]
        start = []
        barrier = threading.Barrier(client_count, action=lambda: start.append(time.perf_counter_ns()))

        def run_worker(number):
            client = clients[number]
            search_times, write_times = [], []
            barrier.wait(timeout=30)
            for block in blocks[number::client_count]:
                for key, vector, payload in block:
                    if key is None:
                        before = time.perf_counter_ns()
                        hits = client.vector_search(NAMESPACE, vector, TOP_K, mode='hnsw', ef=EF)
                        search_times.append(time.perf_counter_ns() - before)
                        if len({hit.key for hit in hits}) != TOP_K or len(hits) != TOP_K:
                            raise RuntimeError('search did not return five distinct memories')
                    else:
                        before = time.perf_counter_ns()
                        inserted = client.vector_set(key, NAMESPACE, vector, payload)
                        write_times.append(time.perf_counter_ns() - before)
                        if inserted != 0:
                            raise RuntimeError(f'expected an update of existing key {key}')
            return search_times, write_times, time.perf_counter_ns()

        workers = list(pool.map(run_worker, range(client_count)))
    elapsed = (max(end for _, _, end in workers) - start[0]) / 1e9
    searches = stats([n for reads, _, _ in workers for n in reads])
    writes = stats([n for _, updates, _ in workers for n in updates])
    if writes['count'] != len(blocks) or searches['count'] != 9 * len(blocks):
        raise RuntimeError('incomplete workload')
    return {'clients': client_count, 'seconds': elapsed, 'ops_per_sec': 10 * len(blocks) / elapsed,
            'search': searches, 'write': writes}


def verify_updates(client, expected):
    for key, payload in expected.items():
        record = client.vector_get(key)
        if record is None or record['payload'] != payload:
            raise RuntimeError(f'missing acknowledged update for {key}')


def measure(server, corpus, blocks, expected, warmup, clients, persistent, directory):
    aof = directory / 'run.aof' if persistent else None
    flags = ['--hnsw', '--idle-ms', '600000']
    with local_server(server, aof, extra_args=flags) as (port, _), Client(port=port, timeout=120) as client:
        for i, vector in enumerate(corpus):
            key = f'memory:{i:08d}'
            if client.execute('vset', key, NAMESPACE, vector, key, -1) != 1:
                raise RuntimeError(f'failed to seed {key}')
        for query in warmup:
            client.vector_search(NAMESPACE, query, TOP_K, mode='hnsw', ef=EF)
        before_bytes = aof.stat().st_size if persistent else None
        result = run_queries(port, clients, blocks)
        result['persistence'] = persistent
        verify_updates(client, expected)
    if persistent:
        result['aof_growth_bytes'] = aof.stat().st_size - before_bytes
        if result['aof_growth_bytes'] <= 0:
            raise RuntimeError('append-only log did not grow after writes')
        # Replay outside the timing interval. Only the canonical values are needed for this check.
        with local_server(server, aof, startup_timeout=300) as (port, _), Client(port=port) as client:
            verify_updates(client, expected)
        result['updates_verified_after_restart'] = len(expected)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', default='./build/server')
    parser.add_argument('--records', type=int, default=100000)
    parser.add_argument('--operations', type=int, default=6400)
    parser.add_argument('--output', type=Path, default=Path('benchmarks/results-mixed.json'))
    args = parser.parse_args()
    if (args.operations < 320 or args.operations % 320 or
            args.records < max(TOP_K, args.operations // 10)):
        parser.error('use a positive multiple of 320 operations and at least one record per update')

    pack = struct.Struct(f'<{DIMENSIONS}f').pack
    corpus = [pack(*row) for row in embeddings(args.records, DIMENSIONS, SEED)]
    blocks, expected = make_workload(args.records, args.operations)
    warmup = list(embeddings(64, DIMENSIONS, SEED + 3))
    report = {
        'environment': environment(args.server),
        'workload': {'records': len(corpus), 'dimensions': DIMENSIONS, 'ef': EF, 'top_k': TOP_K,
                     'hnsw_build': HNSW_BUILD, 'seed': SEED, 'clients': CLIENT_COUNTS,
                     'operations_per_run': args.operations, 'warmup_searches': len(warmup)},
        'method': [
            'One fresh server per row, single synthetic namespace, seeded in identical order. Loading, warmup, and verification excluded.',
            'Each connected client issues one synchronous request at a time; workers start together. Each gets equal numbers of shuffled blocks of nine searches and one update.',
            'Every run uses the same queries, vectors and unique update targets. Concurrent execution order may differ.',
            'Search returns five graph candidates; VSET replaces the embedding and payload of an existing memory. AOF-on fsyncs every successful write before acknowledging it.',
            'Latency includes Python serialization, the localhost round trip, queueing and decoding. Percentiles pool individual operations of the same type. Throughput divides all completed operations by elapsed wall time.',
            'All updated payloads are verified live. Durable runs also replay the log on a fresh server and verify every updated payload again.',
            'One trial per configuration on one host. Closed-loop traffic, no pipelining, disk and filesystem caches uncontrolled, no model inference.',
        ],
        'results': [],
    }
    for i, clients in enumerate(CLIENT_COUNTS):
        # Alternate which mode runs first in each pair.
        for persistent in ((False, True) if i % 2 == 0 else (True, False)):
            print(f'Seeding {len(corpus):,} records, clients={clients}, AOF={persistent}', flush=True)
            with tempfile.TemporaryDirectory(prefix='mixed-load-') as tmp:
                result = measure(args.server, corpus, blocks, expected, warmup, clients, persistent, Path(tmp))
            report['results'].append(result)
            print(json.dumps(result), flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(f'Wrote {args.output}', flush=True)


if __name__ == '__main__':
    main()
