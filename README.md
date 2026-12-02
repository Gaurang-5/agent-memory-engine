# Agent Memory Engine

A Redis-inspired C++17 database that gives a Python agent persistent memory. Save a preference once, restart the server, and a local model can retrieve it by meaning and use it in a later answer.

[![Build and test](https://github.com/Gaurang-5/agent-memory-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/Gaurang-5/agent-memory-engine/actions/workflows/ci.yml)

[Run the demo](#run-the-demo) · [Architecture](#architecture) · [Benchmarks](#benchmarks) · [Python API](docs/usage.md#python-api)

**At 100,000 synthetic memories**, indexed search returned 99.3% of the exact top-five neighbors and cut p95 latency from 20.57 ms to 1.81 ms on an Apple M3 Pro. The benchmark section includes the cost of building the index and what happens when 32 clients search and write at once.

## Run the demo

On macOS or Linux, install a C++17 compiler, CMake 3.16+, Make, and Python 3.10+. From a terminal:

```sh
git clone https://github.com/Gaurang-5/agent-memory-engine.git
cd agent-memory-engine
make demo
```

The offline demo uses a scripted model and runs without an API key or model downloads. It starts a temporary local server, saves a study preference, retrieves it, and answers an FAQ twice to show a cache hit. Run it again to see the preference restored from disk.

**To try it with a real model**, start Ollama and run:

```sh
ollama pull qwen3.5:2b
ollama pull all-minilm
make agent-ai
```

At the prompt, enter `/remember study-style I prefer short Python examples when studying TCP networking.` Then ask **“What kind of examples do I prefer for TCP networking?”** The terminal prints the tool call, the retrieved memory ID and score, and the answer. Use `/quit` when finished. [Recorded local Qwen demo](docs/live-demo.txt)

## Architecture

![System architecture of the Python agent, local inference, C++ storage engine and persistence](docs/diagrams/architecture.svg)

The C++ process owns the data structures. A hash table holds records, AVL trees order sorted sets, and a min-heap schedules expiry. Vector search works within one namespace. Exact mode scores every vector. With `--hnsw`, a graph supplies candidates and the server computes their cosine scores from the stored vectors. Python handles model calls and sends binary requests over TCP. [Architecture notes](docs/architecture.md) · [Wire protocol](docs/protocol.md)

### How an agent recalls a preference

```mermaid
sequenceDiagram
    actor User
    participant Agent as Python agent
    participant Model as Local Ollama
    participant Engine as C++ engine
    User->>Agent: Ask about a saved preference
    Agent->>Model: Question and recall tool definition
    Model-->>Agent: Request recall_memory
    Agent->>Model: Embed the recall query
    Model-->>Agent: Query vector
    Agent->>Engine: Search the user namespace
    Engine-->>Agent: Ranked memory records
    Agent->>Model: Return records as tool output
    Model-->>Agent: Answer using the preference
    Agent-->>User: Display answer and tool trace
```

Users explicitly save and forget memories. The agent can read them through its recall tool. Standalone FAQs use a separate semantic cache scoped by user, model, instructions, embedder, and application context. A qualifying hit reuses the saved answer without calling the chat model. The six-question retrieval fixture returned the expected memory in all six cases. At a 0.95 cache threshold, one of three positive pairs hit and all five negative pairs were rejected. [Evaluation cases](benchmarks/results-all-minilm.json)

### What survives a restart

```mermaid
flowchart TD
    write["Apply a valid write in memory"] --> append["Append timestamped record and CRC32 to log"]
    append --> sync["Flush log with fsync"]
    sync -->|Success| ack["Acknowledge write to client"]
    sync -->|Failure| stop["Stop server without acknowledging write"]
    restart["Restart with the same log"] --> verify["Verify checksums and replay writes in order"]
    verify --> live["Restore live keys and expiration deadlines"]
    live --> serve["Serve queries with the configured search mode"]
```

With persistence enabled, the server flushes each write before acknowledging it. Replay uses the recorded write times so an old memory keeps its original expiration deadline. An incomplete final record can be discarded. A checksum failure in a complete record stops recovery. Indexed mode rebuilds its graph from the stored vectors. [Persistence format](docs/persistence.md) · [Recovery commands](docs/operations.md#inspect-and-recover-a-log)

## Benchmarks

### Exact search and HNSW

At 100,000 vectors, HNSW with `ef=1024` reduced p95 search latency from **20.57 ms to 1.81 ms** and returned **993 of the 1,000** exact top-five neighbors across 200 queries. For a small collection of 1,000 vectors, exact search had lower p95 latency at every tested setting.

| Stored vectors | Exact p95 | HNSW p95 (`ef=1024`) | HNSW recall@5 |
| ---: | ---: | ---: | ---: |
| 1,000 | 0.109 ms | 0.441 ms | 100% |
| 10,000 | 0.598 ms | 0.529 ms | 100% |
| 100,000 | 20.570 ms | 1.810 ms | 99.3% |

![Exact and HNSW search latency and recall at 1k, 10k and 100k vectors, across four search breadths](benchmarks/hnsw-comparison.png)

The index adds cost on writes. Loading 100,000 records took 26.33 seconds with HNSW and 2.91 seconds with exact search alone. Server resident memory immediately after loading was 107.0 MiB and 49.8 MiB, respectively.

The benchmark ran on an Apple M3 Pro with one local Python client, independent synthetic 64-dimensional vectors, and persistence disabled. Latency includes the TCP round trip. Recall measures overlap with exact search on the same queries. Run `make benchmark-hnsw` to repeat the sweep and `make chart-hnsw` to redraw the chart with Matplotlib. [Full measurements](benchmarks/results-hnsw.json) · [Benchmark code](benchmarks/hnsw_benchmark.py)

### Concurrent searches and durable writes

With persistence on, eight clients completed 622 operations per second. Increasing to 32 clients raised search p95 from 22.77 to 58.02 ms and reduced throughput to 593 ops/s. Search and write latency rose together. This is consistent with requests waiting for the same event loop, which handles searches, graph updates, and synchronous log flushes. The run measured client latency across that whole path.

| Concurrent clients | Persistence | Throughput (ops/s) | Search p95 (ms) | Write p95 (ms) |
| ---: | :--- | ---: | ---: | ---: |
| 1 | Off | 612 | 2.04 | 2.29 |
| 1 | On | 553 | 2.25 | 2.81 |
| 8 | Off | 647 | 21.47 | 21.60 |
| 8 | On | 622 | 22.77 | 22.78 |
| 32 | Off | 684 | 48.38 | 48.30 |
| 32 | On | 593 | 58.02 | 58.31 |

![Throughput and p95 latency for searches and writes with 1, 8 and 32 clients, comparing persistence off and on](benchmarks/mixed-load.png)

Each row represents one local run on an Apple M3 Pro, starting with the same 100,000 synthetic 64-dimensional memories. Each run used 5,760 HNSW top-five searches at `ef=1024` and 640 updates to distinct existing memories. Each client used its own TCP connection and waited for a response before sending its next request. Timings exclude loading and warmup and include the Python client round trip. With persistence on, every update was flushed to disk before acknowledgment. All 640 updated payloads were read back after a clean restart in each of the three durable runs.

Run `make benchmark-mixed` to repeat all six configurations. Run `make chart-mixed` with Matplotlib installed to redraw the chart. The report includes p50, p95, p99, operation counts, build settings, and replay checks. [Full measurements](benchmarks/results-mixed.json) · [Benchmark code](benchmarks/mixed_load.py)

## Tests and operating limits

Run `make test` for the seven CTest suites or `make sanitize` for AddressSanitizer and UndefinedBehaviorSanitizer. The tests exercise TCP fragmentation, HNSW updates and deletes, namespace isolation in search, expiry, recovery after process termination, and cache behavior. The GitHub Actions workflow runs on Linux and macOS. [CI runs](https://github.com/Gaurang-5/agent-memory-engine/actions)

This version targets **one trusted host**. The optional token grants instance-wide access and TCP traffic is plaintext. Search, index updates, and log flushes share the event loop. Total memory and log growth are unbounded. Forgetting a record removes it from live search, while historical writes remain in the log. [Operations guide](docs/operations.md)

## Source and credits

The server extends James Smith’s *Build Your Own Redis with C/C++* tutorial. The project adds durable storage, exact and indexed vector search, a Python client, agent memory, semantic caching, and the benchmarks above. The HNSW backend uses vendored hnswlib v0.8.0. See the source notes for attribution and licensing details. [Third-party sources](THIRD_PARTY.md) · [Original tutorial walkthrough](docs/redis-tutorial.md) · [Engineering case study](docs/portfolio-case-study.md)
