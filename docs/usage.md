# Server and Python API

Run shell examples from the repository root.

## Run the server directly

```sh
make
mkdir -p data
./build/server --aof data/memory.aof
```

The default address is `127.0.0.1:1234`. Use `--port`, `--host`, or `--idle-ms` to change it. Omitting `--aof` starts a volatile server. Ctrl+C stops the server and drains the background deletion queue.

The original C++ CLI and tutorial commands still work:

```sh
./build/client ping
./build/client set greeting "hello world"
./build/client get greeting
```

This uses a custom binary protocol, not Redis RESP. Use the included clients; it is not a drop-in replacement for Redis.

## Python API

Use `PYTHONPATH=python` from this folder, or install the package in a virtual environment with `python3 -m pip install -e .`.

```python
from memory_engine import Client, OllamaEmbedder, MemoryStore, SemanticCache

embedder = OllamaEmbedder("all-minilm")

with Client() as client:
    memory = MemoryStore(client, embedder, user="student-1")
    memory.remember(
        "I prefer short Python examples.",
        memory_id="learning-style",
        metadata={"source": "explicit user preference"},
    )
    for item in memory.recall("How should explanations be written?"):
        print(item.id, item.score, item.text)

    cache = SemanticCache(
        client, embedder,
        user="student-1",
        model="my-model-version",
        system_prompt="Answer standalone study questions briefly.",
        threshold=0.95,
        ttl_ms=300_000,
    )
    cache.store("Explain TCP briefly", "TCP provides a reliable, ordered byte stream.")
    result = cache.lookup("Briefly explain TCP")
    if result:
        print(result.answer, result.score, result.matched_prompt)

    memory.forget("learning-style")
```

`Client` also provides binary-safe strings, sorted sets, TTLs, and `vector_set`, `vector_get`, and `vector_search`. Requests use a persistent socket, and one client serializes concurrent calls with a lock. Transport errors close the socket and are not automatically retried because a write's outcome may be unknown.

To use approximate search for agent memory, start the server with `./build/server --hnsw` and construct the store with `MemoryStore(client, embedder, user="student-1", search_mode="hnsw", ef=128)`. The lower-level API accepts `client.vector_search(namespace, vector, k=5, mode="hnsw", ef=128)`. Increase `ef` to explore more candidates. Exact search remains the default. To try indexed recall in the offline agent demo, run:

```sh
PYTHONPATH=python python3 examples/agent_demo.py --start-server ./build/server --hnsw --scripted
```

Memory namespaces include the user, application namespace, and embedder identity. Cache scopes additionally include the response model, system prompt, and explicit context. Pass `context=` when an answer depends on conversation state, retrieved documents, or generation settings. Pin model versions or pass a revision when model weights change.

`cache.answer(prompt, generate, cacheable=True)` wraps a pure answer generator and records hits, misses, and model calls. Caching is off unless the caller opts in. A guard rejects changed numbers and negation; an optional `verifier` can assess candidate reuse. These checks do not prove that two questions have the same answer. Calibrate the threshold on labeled examples for the intended task.
