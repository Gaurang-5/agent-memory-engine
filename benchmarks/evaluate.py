#!/usr/bin/env python3
"""Reproducible local evaluation. Synthetic workloads are not production benchmarks."""
import argparse
import json
import math
from pathlib import Path
import platform
import random
import statistics
import time

from memory_engine import Client, HashEmbedder, MemoryStore, OllamaEmbedder, SemanticCache
from memory_engine.local_server import local_server


def percentile(values, p):
    values = sorted(values)
    return values[min(len(values)-1, math.ceil(p * len(values))-1)]


def evaluate(args):
    rng = random.Random(42)
    vectors = [[rng.uniform(-1, 1) for _ in range(args.dimensions)] for _ in range(args.vectors)]
    norms = [math.sqrt(sum(x*x for x in row)) for row in vectors]
    queries = [[rng.uniform(-1, 1) for _ in range(args.dimensions)] for _ in range(args.queries)]
    embedder = OllamaEmbedder(args.embedding_model) if args.embedding_model else HashEmbedder()
    with local_server(args.server) as (port, _), Client(port=port, timeout=30) as client:
        started = time.perf_counter()
        for i, vector in enumerate(vectors):
            client.vector_set(f'vector:{i:08}', 'benchmark', vector, str(i))
        insert_seconds = time.perf_counter() - started
        latencies, recalls = [], []
        for query in queries:
            norm = math.sqrt(sum(x*x for x in query))
            scores = [sum(a*b for a,b in zip(v, query))/(n*norm) for v,n in zip(vectors,norms)]
            expected = set(sorted(range(len(vectors)), key=lambda i: (-scores[i], i))[:5])
            started = time.perf_counter()
            hits = client.vector_search('benchmark', query, k=5)
            latencies.append((time.perf_counter()-started)*1000)
            actual = {int(hit.payload) for hit in hits}
            recalls.append(len(actual & expected)/len(expected))

        memories = MemoryStore(client, embedder, 'evaluation', 'retrieval-fixture')
        documents = {
            'tcp': 'TCP provides reliable ordered delivery of a byte stream.',
            'udp': 'UDP sends datagrams without guaranteed delivery or ordering.',
            'ttl': 'TTL expiration removes a cached item when its deadline passes.',
            'avl': 'An AVL tree maintains balance using rotations for logarithmic lookup.',
            'style': 'The student prefers short Python code examples.',
            'persistence': 'An append-only log restores saved data after a server restart.',
        }
        questions = [
            ('Which protocol provides reliable ordered delivery?', 'tcp'),
            ('Which protocol sends unreliable datagrams?', 'udp'),
            ('How are cached entries removed after a deadline?', 'ttl'),
            ('What tree uses rotations to stay balanced?', 'avl'),
            ('What kind of code examples does the student prefer?', 'style'),
            ('How can saved data survive a server restart?', 'persistence'),
        ]
        for key, text in documents.items():
            memories.remember(text, memory_id=key)
        retrieval = []
        for question, expected in questions:
            hits = memories.recall(question, k=1, min_score=-1)
            actual = hits[0].id if hits else None
            retrieval.append({'question':question, 'expected':expected, 'actual':actual, 'correct':actual==expected})

        # Each pair gets a fresh scope: no train/evaluation overlap or accumulated hits.
        pairs = [
            ('Explain TCP briefly', 'Briefly explain TCP', True),
            ('What is a cache TTL?', 'What does time to live mean in caching?', True),
            ('Describe reliable network delivery', 'Explain reliable data transmission', True),
            ('Enable access for 10 users', 'Do not enable access for 10 users', False),
            ('Store data for 30 days', 'Store data for 300 days', False),
            ('Explain TCP', 'Explain UDP', False),
            ('What is a binary tree?', 'What is a binary file?', False),
            ('How do I save my data?', 'How do I delete my data?', False),
        ]
        cache_results = []
        for i, (original, query, should_hit) in enumerate(pairs):
            cache = SemanticCache(client, embedder, user='evaluation', model='fixture-v1',
                                  system_prompt='standalone FAQ', namespace=f'pair:{i}', threshold=args.threshold)
            cache.store(original, 'reference answer')
            result = cache.lookup(query)
            cache_results.append({'original':original, 'query':query, 'should_hit':should_hit,
                                  'hit':result is not None, 'score':result.score if result else None})
        hits = sum(row['hit'] for row in cache_results)
        false_hits = sum(row['hit'] and not row['should_hit'] for row in cache_results)
        positive_count = sum(row['should_hit'] for row in cache_results)
        correct_hits = sum(row['hit'] and row['should_hit'] for row in cache_results)
        report = {
            'environment': {'platform':platform.platform(), 'python':platform.python_version()},
            'limitations': ['Single-process localhost run; not a production or concurrent-load benchmark.',
                            'Vector workload is synthetic; persistence is disabled during latency measurement.',
                            'Semantic/cache datasets are tiny hand-written fixtures, not general accuracy estimates.',
                            'No LLM is called; cache hits count potentially avoided calls, not measured token savings.'],
            'vector_search': {'vectors':args.vectors, 'dimensions':args.dimensions, 'queries':args.queries,
                              'top_k':5, 'recall_at_5':statistics.mean(recalls),
                              'insert_seconds':insert_seconds,
                              'latency_ms':{'p50':percentile(latencies,.5), 'p95':percentile(latencies,.95),
                                            'p99':percentile(latencies,.99)}},
            'memory_retrieval': {'embedder':embedder.identity, 'top1_accuracy':sum(r['correct'] for r in retrieval)/len(retrieval),
                                 'cases':retrieval},
            'cache': {'threshold':args.threshold, 'cases':cache_results, 'hits':hits,
                      'incorrect_hits':false_hits, 'incorrect_fraction_of_hits':false_hits/hits if hits else None,
                      'positive_pair_hit_rate':correct_hits/positive_count,
                      'potential_calls_avoided':hits, 'total_requests':len(pairs)},
        }
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', default='./build/server')
    parser.add_argument('--vectors', type=int, default=1000)
    parser.add_argument('--dimensions', type=int, default=64)
    parser.add_argument('--queries', type=int, default=50)
    parser.add_argument('--embedding-model', help='use an installed Ollama embedding model instead of lexical hashing')
    parser.add_argument('--threshold', type=float, default=.95)
    parser.add_argument('--output', default='benchmarks/results-offline.json')
    args = parser.parse_args()
    if args.vectors < 5 or args.queries < 1 or not 1 <= args.dimensions <= 4096:
        parser.error('require vectors >= 5, queries >= 1, dimensions between 1 and 4096')
    report = evaluate(args)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({k:v for k,v in report.items() if k not in ['memory_retrieval','cache']}, indent=2))
    print('Memory top-1:', report['memory_retrieval']['top1_accuracy'])
    print('Cache hits / false hits:', report['cache']['hits'], '/', report['cache']['incorrect_hits'])
    print('Full report:', output)


if __name__ == '__main__':
    main()
