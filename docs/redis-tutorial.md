# Original Redis Tutorial Version

This page records the initial tutorial-only version. Its scope and test counts describe that earlier stage. For the current memory engine, persistence, Python client, and AI demo, use the [current README](../README.md).

A working C++ key-value server based on James Smith's [Build Your Own Redis](https://build-your-own.org/redis/). This project uses the final chapter's data structures and server as its foundation, with a new command-line client, build files, regression tests, and fixes for networking, expiration, and shutdown. Source attribution is recorded in [THIRD_PARTY.md](../THIRD_PARTY.md).

The server stores strings and sorted sets in memory. It handles concurrent TCP connections through a nonblocking `poll()` loop, grows its hash tables incrementally, indexes sorted sets with an AVL tree, schedules expiration with a min-heap, and frees large sorted sets in a worker pool.

## Build and run

Requirements: macOS or Linux, Clang or GCC with C++17 support, CMake 3.16 or newer, Make, and Python 3 for the tests. No third-party runtime packages are needed. The binary protocol assumes a little-endian machine.

From this folder:

```sh
make
./build/server
```

The server prints `Listening on 127.0.0.1:1234`. In another terminal, from the project root:

```sh
./build/client ping
./build/client set greeting "hello world"
./build/client get greeting
./build/client del greeting
```

`ping` prints `"PONG"`, `set` prints `(nil)`, and `get` prints `"hello world"`. Press Ctrl+C in the server terminal to stop it. Shutdown closes connections, frees the database, and waits for queued background deletions.

Choose another port with matching server and client options:

```sh
./build/server --port 6380 --idle-ms 30000
./build/client --port 6380 ping
```

Both programs accept `--host` with an IPv4 address and `--help`. The default idle timeout is 60 seconds. The server accepts `--port 0` to let the OS choose an available port and prints that port at startup. The client makes one request per invocation; quote arguments containing spaces or empty strings.

## Commands

Command names are case-insensitive. Keys, values, and sorted-set member names are case-sensitive and binary-safe on the wire. Shell arguments cannot contain NUL bytes; the protocol tests exercise those values directly.

| Command | Result |
| --- | --- |
| `ping` | `PONG` |
| `set key value` | Store or update a string; return nil |
| `get key` | String value, or nil if missing |
| `del key` | 1 if removed, otherwise 0 |
| `keys` | Array of unexpired keys, in unspecified order |
| `zadd key score member` | Add a member or update its score; 1 for new, 0 for updated |
| `zscore key member` | Score, or nil if missing |
| `zrem key member` | 1 if removed, otherwise 0 |
| `zquery key score member offset limit` | Flat array of alternating member names and scores |
| `pexpire key milliseconds` | Set a TTL; 1 if the key exists, otherwise 0 |
| `pttl key` | Remaining milliseconds, -1 for no TTL, -2 for missing |

Sorted-set example:

```sh
./build/client zadd leaderboard 100 alice
./build/client zadd leaderboard 150 bob
./build/client zadd leaderboard 150 carol
./build/client zquery leaderboard 0 "" 0 6
./build/client zscore leaderboard alice
```

`zquery` starts at the first `(score, member)` pair greater than or equal to the supplied pair, moves by `offset`, then walks forward. Equal scores are ordered by member bytes. Negative offsets move backward from the starting pair. If there is no starting pair or the offset goes outside the set, the result is empty.

Following the tutorial, `limit` counts array elements, so use `2 * number_of_members`. Each result is emitted as a whole name/score pair; an odd positive limit can return one extra element. A nonpositive limit returns an empty array. Scores must be finite numbers.

Expiration example:

```sh
./build/client set session temporary
./build/client pexpire session 5000
./build/client pttl session
```

Expiration uses monotonic time. A zero TTL expires immediately. Following the tutorial, a negative TTL removes expiration, and updating an existing string with `set` preserves its TTL. A string command on a sorted set, or a sorted-set command on a string, returns a type error. Delete a key before changing its type.

## Tests

```sh
make test
make sanitize
```

CTest runs five C++ suites for AVL balancing, rank offsets, the expiry heap, hash-table collisions and resizing, and worker-pool shutdown. The Python suite starts temporary servers on OS-assigned ports and runs 17 TCP integration tests. Tests cover all commands, binary values, numeric errors, expiration, random sorted-set operations, fragmented and pipelined requests, concurrent clients, large replies, slow readers, malformed frames, idle timeouts, disconnects, and the CLI.

`make sanitize` builds separately with AddressSanitizer and UndefinedBehaviorSanitizer. Tests need permission to bind localhost sockets. Assertions remain enabled in every build because the tutorial uses them for invariant checks.

## Read the code

| File | What to study |
| --- | --- |
| `src/server.cpp` | TCP connections, framing, command dispatch, backpressure, timers |
| `src/client.cpp` | Request encoding and checked response decoding |
| `src/hashtable.cpp` | Chained hash table and incremental rehashing |
| `src/avl.cpp` | Rotations, balancing, subtree counts, rank offsets |
| `src/zset.cpp` | Hash lookup by member plus ordered lookup by score |
| `src/heap.cpp` | Expiration heap with indices stored in entries |
| `src/list.h` | Intrusive list for idle connections |
| `src/thread_pool.cpp` | Mutex, condition variable, task queue, shutdown |
| `tests/` | Data-structure invariants and network regression cases |

See [docs/architecture.md](architecture.md) for the chapter map and [docs/protocol.md](protocol.md) for the wire format.

## Scope

This is an educational, in-memory server. It uses the book's custom protocol, so use `build/client`; ordinary `redis-cli` and Redis libraries cannot connect to it. Data is lost when the process stops. Persistence, replication, authentication, TLS, eviction, and the full Redis command set are outside this project's scope.

It binds to localhost by default. Frames are limited to 32 MiB, and response generation pauses for slow readers, but the total database size, number of connections, and background deletion queue are not globally capped. `keys` scans the database. Use it for local development and study, not as an exposed production service.
