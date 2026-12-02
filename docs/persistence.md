# Append-only persistence

Pass `--aof PATH` to enable persistence. The parent directory must exist when starting the C++ binary directly. Demo scripts create their own data directory. The server creates a new log with mode `0600` and takes an exclusive advisory lock for its lifetime; a second server cannot open the same file while the first holds the lock.

The file begins with the eight-byte version marker `MEMLOG01`. Each record contains an unsigned 32-bit payload length, a CRC32 checksum of the payload, and the payload itself. Payloads contain a 64-bit epoch timestamp, a 32-bit argument count, and length-prefixed command arguments. Numeric fields use little-endian byte order. Only successful mutating commands are recorded: `set`, `del`, `zadd`, `zrem`, `pexpire`, and `vset`. Read-only operations and rejected commands are not logged.

A command executes in memory, then the record is appended and `fsync` completes before the response is sent. If writing or syncing fails, the server exits without acknowledging the mutation. This prevents it from continuing to serve a state that may disagree with durable storage. A client disconnected during a write cannot tell whether that write committed; the Python client does not retry automatically. Successful acknowledgments mean the OS reported the flush complete. Durability still depends on the filesystem and hardware honoring that operation.

## Expiration during recovery

Replaying `pexpire key 5000` as a fresh five-second TTL would incorrectly extend the key's lifetime after every restart. The log therefore records each command's execution time. Recovery executes commands against their historical timestamps, including lazy expiration before lookups. It then translates surviving deadlines into the current process's monotonic clock.

This preserves distinctions such as updating a value before its TTL expires versus recreating a key after expiration. The tests cover both cases, negative TTL removal, downtime expiration, and changing an expired key to another type. Runtime timestamps advance from a wall-clock anchor using monotonic elapsed time. On restart, the anchor is at least the last recorded timestamp, avoiding backward record ordering if the wall clock moved backward. Large wall-clock changes across restarts can still change expiration timing.

## Interrupted writes and corruption

A final record with an incomplete header or body is treated as an interrupted append. Recovery truncates only that incomplete suffix, syncs the file, and reports its byte offset on stderr. Valid earlier records remain intact. A complete record with a bad checksum, an invalid header, impossible lengths, or a failed replay command causes startup to fail. The server does not silently skip complete corrupt records.

CRC32 detects accidental corruption; it does not authenticate the file or make it safe to accept untrusted modifications. Length corruption that makes the final body appear incomplete cannot always be distinguished from an interrupted append. Keep backups of important logs before attempting manual recovery.

The current tests exercise clean restarts, process termination with SIGKILL after acknowledged writes, partial final records, altered payload checksums, and competing writers. They do not simulate hardware power loss or every possible storage failure.

## Current tradeoffs

Every write performs a synchronous flush on the event-loop thread. This is intentionally simple and can limit throughput. The log grows with command history and is replayed from the beginning. There is no compaction, snapshotting, replication, encryption, or log rotation.

Deleting a key or forgetting a memory is a logical deletion, persisted by a later delete record. Its older value remains in historical log bytes. Do not treat this as secure erasure.
