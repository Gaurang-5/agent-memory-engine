# Running on one trusted host

Build with `make` and run `make test` before starting a persistent instance. Run the process under a dedicated operating-system account with access to its data directory. The default listener is localhost and accepts up to 128 clients. Set `--max-clients N` to change that limit. Excess connections are closed, and existing connections keep working.

## Authentication

Set `MEMORY_ENGINE_TOKEN` in the server and client environments. For interactive setup in zsh or bash, the following reads the token without displaying it or placing its value in the command line.

```sh
read -s MEMORY_ENGINE_TOKEN
export MEMORY_ENGINE_TOKEN
mkdir -p data
./build/server --aof data/memory.aof --auth-env MEMORY_ENGINE_TOKEN
```

Use a separate terminal with the same environment variable for the client. `--auth-env NAME` selects another variable and requires it to be nonempty. Without that flag, setting `MEMORY_ENGINE_TOKEN` still enables authentication automatically. An unset variable preserves the localhost demo's original behavior. Non-loopback listeners require a configured token.

```sh
./build/client --auth-env MEMORY_ENGINE_TOKEN ping
```

The Python client reads `MEMORY_ENGINE_TOKEN` by default. Applications may also pass `Client(token=...)` using their own secret configuration. Each connection authenticates before commands execute. An invalid authentication attempt clears that connection's authentication state. Authentication requests and rejected writes are excluded from the append-only log.

The token grants access to the entire server. Application namespaces organize records but do not enforce per-user authorization. TCP traffic is plaintext. Use localhost on a trusted machine, or provide transport encryption and access controls outside this server for a remote deployment.

## Inspect and recover a log

Stop the server with Ctrl+C before inspecting its log. The inspection tool takes a shared file lock, which conflicts with the running server's exclusive lock.

```sh
python3 tools/aof_tool.py data/memory.aof
python3 tools/aof_tool.py data/memory.aof --recover-to data/recovered.aof
./build/server --aof data/recovered.aof --auth-env MEMORY_ENGINE_TOKEN
```

Inspection reports record count, valid-prefix length, and whether a final record is incomplete. A recovery copy contains all structurally valid complete records. Complete checksum failures abort the operation. The destination must be new. The tool leaves the source file intact, syncs the copy, publishes it atomically, and syncs its directory. Full command semantics are validated when the server replays the copy.

The same copy operation can back up a clean log while the server is stopped. Store backups with the same access restrictions as the original because they contain saved text and historical deleted values. To restore, start the server with the verified copy as its `--aof` path.

## Operating limits

The connection limit bounds simultaneous clients. Individual frames are limited to 32 MiB, vector dimensions to 4,096, and search results to 1,000 records. Total database memory and log growth remain unbounded. Monitor disk space and process memory before running a sustained workload.

Vector searches and disk flushes run on the event-loop thread. Use measured workload sizes when deciding whether the server fits an application. The project currently provides local single-server operation with authentication and tested recovery. TLS, role-based access, log compaction, replication, and deployment-specific load testing remain future work.
