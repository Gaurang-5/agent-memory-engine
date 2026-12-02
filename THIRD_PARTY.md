# Source attribution

The starting implementation comes from **James Smith, Build Your Own Redis with C/C++**:

- Guide: https://build-your-own.org/redis/
- Source archive: https://build-your-own.org/redis/src.tgz
- Retrieved: 2026-12-02
- Archive SHA-256: `1007478bb0a92ce0460e478290547f968ad6b48691287d82b11b7c9bc7716e17`

`src/server.cpp` was adapted from `redis/14/14_server.cpp`. The AVL tree, hash table, sorted set, heap, linked list, common helpers, and thread pool were imported from `redis/14/`. The tests `test_avl.cpp`, `test_offset.cpp`, and `test_heap.cpp` came from chapters 10, 11, and 13, respectively. Imported files carry an attribution comment.

Local additions include the CMake and Make setup, `src/client.cpp`, `src/options.h`, the hash-table and thread-pool tests, the TCP integration suite, and documentation. The server changes add configurable localhost binding, CLI options, `ping`, case-insensitive commands, strict number parsing, lazy expiration, bounded response construction, output backpressure, disconnect handling, and graceful shutdown. The thread pool now drains its queue and joins workers on shutdown.

The downloaded archive contains no license file or explicit license grant. This project preserves attribution and does not assign a new license to the imported code. Check the author's terms before redistributing it under a license.

The memory-engine extension adds original local modules `src/aof.*` and `src/vector_math.*`, vector commands in `src/server.cpp`, the `python/memory_engine` package, the agent demonstration, recovery/vector/cache tests, and evaluation scripts. Ollama runs separately and supplies chat inference and embeddings through its documented HTTP API. Downloaded model weights are stored by Ollama outside this repository and are not bundled here; their respective model licenses apply.

The approximate vector index uses [hnswlib v0.8.0](https://github.com/nmslib/hnswlib/releases/tag/v0.8.0). Its vendored C++ headers and Apache License 2.0 are in [third_party/hnswlib](third_party/hnswlib). The [release source archive](https://codeload.github.com/nmslib/hnswlib/tar.gz/refs/tags/v0.8.0) has SHA-256 `cf61d7dd8dc9bfba7f4abe0ed26698e90ac9f49a0badb2e1b0f3ba89b72cf3bb`. Two local changes in `hnswalg.h` reduce label-lock stripes to one for the single-threaded event loop and use the existing byte-copy setter for potentially unaligned packed labels. The wrapper selects the library's portable distance code.
