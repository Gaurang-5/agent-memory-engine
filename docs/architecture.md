# Architecture and reading order

Start with `server.cpp` at `main()`. The listener and accepted sockets are nonblocking. Each connection owns input and output buffers, readiness flags, and a node in the idle list. `poll()` reports which sockets can make progress. The loop accepts clients, reads and writes bytes, then processes timers.

A read may contain part of one request or several requests. `try_one_request()` waits for a complete frame, validates its argument lengths, executes one command, and appends a typed response. Unconsumed bytes remain available for the next request. `pump_requests()` stops generating replies when pending output reaches 1 MiB. A single reply can exceed that watermark but cannot exceed 32 MiB. Reads resume after output drains; buffered requests resume after writes without requiring new input.

Only the event-loop thread owns live keys and connection state. A key is an `Entry` with a string value or a `ZSet`, plus its hash-table node and optional expiration-heap index. The database hash table migrates entries between two tables during resizing. This spreads rehashing work across operations.

A sorted-set member belongs to two indexes: a hash table for lookup by name, and an AVL tree ordered by `(score, name)`. Tree nodes store subtree sizes, which allow rank offsets in logarithmic time. Changing a score removes and reinserts the tree node while retaining the member's identity in the hash table.

Expiration uses a min-heap ordered by monotonic deadlines. Each heap item points back to its key's heap index, so moving a heap item updates that index. The loop removes at most 2,000 expired keys per timer pass. Command lookups also remove expired entries immediately, and `keys` excludes expired entries. This prevents the timer work limit from exposing stale values.

Idle connections are ordered by last activity in a doubly linked list. An I/O event moves a connection to the tail. The head therefore provides the earliest idle deadline without scanning every connection.

Deleting a sorted set with more than 1,000 members first detaches the key from the database and expiration heap. Four worker threads handle its destruction. Workers never access live database state. SIGINT or SIGTERM stops the event loop; shutdown frees remaining entries and joins workers after the deletion queue drains.

## Guide chapters

| Guide topic | Local implementation |
| --- | --- |
| 2-4: sockets, client/server, framing | `server.cpp`, `client.cpp` |
| 5-6: concurrency and event loop | `Conn`, `handle_read`, `handle_write`, main poll loop |
| 7: key-value commands | `do_get`, `do_set`, `do_del`, `do_keys` |
| 8: hash tables | `hashtable.h`, `hashtable.cpp` |
| 9: serialization | `out_*` helpers and client `Reader` |
| 10: balanced trees | `avl.h`, `avl.cpp` |
| 11: sorted sets | `zset.h`, `zset.cpp`, `do_z*` handlers |
| 12: timers and idle timeout | `list.h`, `next_timer_ms`, `process_timers` |
| 13: TTL and heap | `heap.h`, `heap.cpp`, `entry_set_ttl`, `db_lookup` |
| 14: thread pool | `thread_pool.h`, `thread_pool.cpp`, `entry_del` |

The source tree contains the integrated final project. Earlier chapter snapshots remain available from the author's archive linked in `THIRD_PARTY.md`.

## Memory-engine extensions

The integrated server now adds a vector entry type. Each vector entry owns a normalized float32 embedding, namespace, and opaque payload. A namespace index holds pointers to live entries. Deletion removes the pointer before destroying the entry. The existing hash table resolves record keys and the existing TTL heap expires all entry types.

`vector_math.cpp` validates and normalizes vectors and computes cosine similarity. Exact `vsearch` scans the namespace, keeps the best `k` entries in a heap, and sorts the hits for output. This takes O(ND + N log k) time for N entries of D dimensions and O(k) candidate memory.

The `--hnsw` option maintains a graph per vector namespace. An indexed query traverses its namespace's graph, looks up candidate keys in the database, and computes cosine scores from the stored vectors. Updates, deletes, and expiration follow the database entry lifecycle. The log stores the underlying records, so the server can restore the same data in either search mode. Rebuilding the graphs adds to startup time.

The wrapper uses hnswlib 0.8.0 with `M=16`, `efConstruction=100`, and graph seed 100. It reuses deleted slots and releases the graph when a namespace becomes empty. The query's `ef` is independent of the construction settings. Both search modes consult the earliest deadline in the global TTL heap before checking a namespace for expired entries. When nothing is due, writes and indexed queries skip that namespace scan.

`aof.cpp` owns disk framing, checksums, locking, recovery, and flushing. `server.cpp` coordinates command replay and clock translation. See `persistence.md` for acknowledgment and recovery semantics. Inference never runs in the C++ process, but exact vector scoring and synchronous disk flushes do run on its event-loop thread.

The `python/memory_engine` package contains the wire client, embedding adapters, scoped memory API, semantic cache, and bounded agent tool loop. The offline embedder uses lexical hashing and the offline model is a scripted fixture. Ollama adapters call the documented [embedding endpoint](https://docs.ollama.com/api/embed) and [chat endpoint](https://docs.ollama.com/api/chat). The real agent follows the [tool-calling exchange](https://docs.ollama.com/capabilities/tool-calling): the model requests memory, Python executes the allowed tool, and the returned data is sent back for a final answer.

Memory writes remain explicit application commands. The model tool receives a user-scoped memory store and has no shell, filesystem, arbitrary database, or deletion tool. Retrieved memories are labeled as data in the system prompt. This reduces the action surface but does not prove that a model will never be influenced by instructions inside stored text.

The cache is separate from agent memory. It never writes cache hits back as new answers. User, model, embedding identity, system prompt, and explicit context contribute to the cache namespace. Context must include any relevant source versions or conversation state; callers remain responsible for choosing it. Cache rejection heuristics and optional verification operate after vector retrieval. The cache is opt-in for a generator call and bypassed for the demo agent's tool turns.
