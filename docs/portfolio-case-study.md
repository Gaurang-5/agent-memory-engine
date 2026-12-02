# C++ Memory Engine for AI Agents

## Project summary

This project connects a C++ storage server to a Python AI agent. The server stores strings, sorted sets, and embedding vectors. The Python layer lets an agent retrieve saved user preferences and lets an application reuse eligible answers through semantic caching. An append-only log preserves data across restarts.

The project began with James Smith's Build Your Own Redis tutorial. Its original networking and data structures provided the foundation. The extensions add persistence, vector search, Python integration, agent memory, semantic caching, access controls, recovery tooling, and evaluation. AI assistance was used for implementation and testing. The source attribution is recorded in `THIRD_PARTY.md`.

## Engineering work

The C++ event loop handles nonblocking TCP connections, partial reads and writes, pipelined requests, and slow-reader backpressure. The tutorial's hash table performs incremental rehashing. AVL trees index sorted sets, a min-heap schedules expiration, and a worker pool destroys large sorted sets.

The vector layer stores normalized float32 embeddings and searches a requested namespace using cosine similarity. A bounded heap retains the best results and key ordering resolves equal scores. The Python client provides binary-safe requests, checked response decoding, authentication, and explicit transport errors.

Persistence uses a versioned append-only log with CRC32 checksums and an exclusive file lock. Successful writes are synced before acknowledgment. Recovery replays commands against their original timestamps, then converts surviving expiration deadlines to the new process's monotonic clock. This prevents a restart from granting old entries a fresh TTL.

The memory API stores records with IDs, text, metadata, and optional expiry. The model receives a read-only memory-retrieval tool. Users explicitly save and forget memories through application commands. The cache scopes answers by user, model, embedding identity, instructions, and application-provided context. It records match provenance and supports a verifier callback. A heuristic rejects some changes in negation and numbers, with correctness still dependent on evaluation for the intended task.

The final local hardening pass adds per-connection token authentication, a configurable connection limit, and a recovery-copy utility that preserves the source log. The token controls access to the whole instance. Per-user authorization and encrypted transport would require additional work for a hosted deployment.

## Verification and measured results

The test suite exercises the data structures and the full TCP path. Coverage includes fragmented requests, concurrent clients, wrong-type operations, binary values, large replies, idle timeouts, malformed input, vector dimensions, cache scoping, agent tool limits, authentication, connection admission, and recovery. Persistence checks include acknowledged writes followed by SIGKILL, downtime expiration, incomplete final records, checksum corruption, and competing writers.

An independent Python reference matched all top-5 results for 50 synthetic queries against 1,000 vectors of 64 dimensions. In the recorded all-minilm evaluation, median vector-search round-trip latency was about 0.159 ms and p95 was about 0.270 ms. The workload used one local client with persistence disabled. These figures describe that experiment and include Python client overhead.

The six-question memory fixture retrieved the expected memory in all six cases with all-minilm. At a cache threshold of 0.95, one of three positive paraphrase pairs hit, while none of five negative pairs hit. The sample is small, and the low positive-pair hit rate demonstrates a measurable tradeoff between reuse and conservative matching. Full cases and timings are saved in `benchmarks/results-all-minilm.json`.

A separate benchmark compared the exact scan with a per-namespace hnswlib index. With 100,000 synthetic vectors and 200 held-out queries on an Apple M3 Pro, p95 latency fell from 20.57 ms to 1.81 ms at `ef=1024`. Indexed search recovered 99.3% of the exact top-five neighbors. Loading the index and records took 26.33 s compared with 2.91 s for the records alone. With 1,000 vectors, the exact scan had lower p95 latency than all four indexed settings. The run used one local client with persistence disabled. [Benchmark data and methodology](../benchmarks/results-hnsw.json)

The real demonstration used local Qwen 3.5 2B and all-minilm models. Qwen requested a saved preference through the memory tool, answered using the returned record, and a rephrased standalone question reused a cached answer. A subsequent server run restored the preference and cache from disk. The recorded transcript is in `docs/live-demo.txt`.

## Tradeoffs

Exact vector scans provide a simple correctness baseline but consume event-loop time as a collection grows. Synchronous flushing simplifies acknowledgment semantics but makes writes dependent on disk latency. The server has a custom protocol, instance-wide authentication, and logical deletion. Log compaction, bounded total memory, TLS, replication, and broader deployment testing remain open engineering work.

## Resume wording after reviewing the implementation

**C++ Memory Engine for AI Agents | C++, Python, TCP, Ollama**

- Extended a tutorial-based C++ database with durable append-only storage, exact cosine vector search, and a Python client for scoped agent memory and semantic caching.
- Added authenticated connections and log-recovery tooling, and validated crash recovery, expiration, concurrent clients, and cache behavior through automated regression and sanitizer checks.
- Integrated local Qwen inference and all-minilm embeddings, with reproducible retrieval, cache-quality, and vector-search latency evaluations.
- Integrated a per-namespace HNSW index into a C++ memory engine. On a local benchmark of 100,000 synthetic vectors, it reduced p95 latency from 20.57 ms to 1.81 ms at 99.3% recall@5.

Be prepared to explain the write acknowledgment path, TTL replay, vector-search complexity, cache context selection, and the limits of the reported evaluation. The repository and this case study preserve the tutorial attribution and implementation-assistance disclosure.
