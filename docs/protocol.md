# Binary protocol

The protocol follows the tutorial's length-prefixed format. Integers use little-endian byte order. A score is an IEEE 754 binary64 value. The C++ programs use native representations and therefore require a little-endian host. This is not the Redis RESP protocol.

Every request and response starts with a four-byte unsigned body length. The length excludes this header and must not exceed 32 MiB.

## Request

The body contains an unsigned 32-bit argument count followed by each argument's unsigned 32-bit byte length and raw bytes:

```text
u32 body_length
  u32 argument_count
  u32 argument_1_length
  byte[argument_1_length] argument_1
  ...
```

The first argument is the command. Up to 200,000 arguments are accepted by the frame parser; individual commands enforce their own arity. Empty strings are valid arguments. Embedded NUL bytes do not terminate a value. Trailing bytes, truncated argument fields within a complete frame, and oversized frames cause that connection to close. An incomplete frame remains buffered until more bytes arrive, the peer closes, or the idle timeout fires.

Clients may pipeline multiple frames without waiting for responses. Responses remain in request order. The server supports partial reads and writes.

## Response

The body contains one typed value:

| Tag | Meaning | Bytes after tag |
| --- | --- | --- |
| 0 | Nil | None |
| 1 | Error | `u32 code`, `u32 message_length`, message bytes |
| 2 | String | `u32 byte_length`, raw bytes |
| 3 | Integer | Signed 64-bit integer |
| 4 | Double | Eight-byte floating-point value |
| 5 | Array | `u32 element_count`, then that many typed values |

The error codes are 1 for an unknown command or wrong arity, 2 for a response exceeding the limit, 3 for a value-type mismatch, and 4 for an invalid numeric argument. Command errors return a response and leave the connection usable. The CLI exits with status 1 for server or transport errors, 2 for invalid CLI options, and 0 for a successful command.

For example, `ping` is this 16-byte request:

```text
0c 00 00 00  # body length: 12
01 00 00 00  # argument count: 1
04 00 00 00  # argument length: 4
70 69 6e 67  # ping
```

The response is a string containing `PONG`:

```text
09 00 00 00  # body length: 9
02           # string tag
04 00 00 00  # string length: 4
50 4f 4e 47  # PONG
```

`tests/integration.py` includes a separate Python encoder and decoder that can serve as a small client reference.

## Vector commands

The same framing now carries these commands. A vector argument is a packed little-endian float32 byte string, not a JSON array. Use the Python client for packing; shell arguments cannot reliably carry arbitrary binary vectors.

| Command | Response |
| --- | --- |
| `vset key namespace vector_bytes payload ttl_ms` | Integer 1 for a new record, 0 for an update |
| `vget key` | `[namespace, payload, normalized_vector_bytes]`, or nil |
| `vsearch namespace vector_bytes k minimum_cosine [mode [ef]]` | Array of `[key, cosine_score, payload]` rows |

Vectors have 1 to 4,096 dimensions and must be finite and nonzero. All live entries in one namespace must have the same dimension. A namespace whose records have all expired or been deleted can be reused with another dimension. The namespace is 1 to 1,024 bytes. `k` must be between 1 and 1,000; the minimum score must be finite and within [-1, 1]. Results are sorted by decreasing score, then increasing key bytes to resolve ties. Search examines only the requested namespace and excludes expired records.

Omit the mode or send `exact` for an exhaustive search. Start the server with `--hnsw` to enable the additional `hnsw` mode. Its optional integer `ef` sets the search breadth and ranges from `k` to 4,096. The default is the larger of 64 and `k`. The server assigns exact cosine scores to the returned candidates and applies the same minimum score and result ordering. Graph traversal can miss a neighbor, including one that meets the score threshold. Requesting HNSW on an exact-only server returns an error.

`vset` atomically updates the vector, payload, and TTL. A negative TTL removes expiration; zero expires the record immediately. Existing records must already have vector type and the same namespace. Use `del`, `pexpire`, and `pttl` on vector keys as on other keys. `get` and `set` reject vector keys. Payloads are opaque bytes; the Python memory and cache APIs encode their records as JSON.

## Connection authentication

When a token is configured, send `auth token` before any other command. Success returns the string `OK`. Failure or an unauthenticated request returns error code 5. Failed authentication clears the connection's authenticated state. All command names are case-insensitive. Authentication is per connection and is excluded from persistence.
