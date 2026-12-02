"""Binary-safe synchronous client. Transport failures are never retried implicitly."""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
import socket
import struct
import threading

MAX_MESSAGE = 32 << 20


class ServerError(Exception):
    def __init__(self, code: int, message: str):
        self.code = code
        super().__init__(message)


class ProtocolError(Exception):
    pass


def encode_request(args) -> bytes:
    if len(args) > 200_000:
        raise ValueError("too many arguments")
    body = bytearray(struct.pack('<I', len(args)))
    for arg in args:
        if isinstance(arg, str):
            arg = arg.encode('utf-8')
        elif isinstance(arg, (int, float)):
            arg = str(arg).encode('ascii')
        elif not isinstance(arg, bytes):
            raise TypeError('arguments must be str, bytes, int, or float')
        if len(body) + 4 + len(arg) > MAX_MESSAGE:
            raise ValueError('request exceeds 32 MiB')
        body += struct.pack('<I', len(arg)) + arg
    return struct.pack('<I', len(body)) + body


def decode_response(data: bytes):
    pos = 0

    def take(fmt):
        nonlocal pos
        size = struct.calcsize('<' + fmt)
        if size > len(data) - pos:
            raise ProtocolError('truncated response')
        result, = struct.unpack_from('<' + fmt, data, pos)
        pos += size
        return result

    def string():
        nonlocal pos
        size = take('I')
        if size > len(data) - pos:
            raise ProtocolError('truncated string')
        result = data[pos:pos + size]
        pos += size
        return result

    def value(depth=0):
        if depth > 64:
            raise ProtocolError('response nesting exceeds limit')
        tag = take('B')
        if tag == 0:
            return None
        if tag == 1:
            return ServerError(take('I'), string().decode('utf-8', errors='replace'))
        if tag == 2:
            return string()
        if tag == 3:
            return take('q')
        if tag == 4:
            return take('d')
        if tag == 5:
            count = take('I')
            if count > len(data) - pos:
                raise ProtocolError('invalid array length')
            return [value(depth + 1) for _ in range(count)]
        raise ProtocolError('unknown response tag')

    result = value()
    if pos != len(data):
        raise ProtocolError('trailing response data')
    if isinstance(result, ServerError):
        raise result
    return result


def pack_vector(vector) -> bytes:
    values = list(vector)
    if not 1 <= len(values) <= 4096 or any(not math.isfinite(x) for x in values):
        raise ValueError('vectors require 1..4096 finite values')
    if not any(values):
        raise ValueError('zero vectors are not supported')
    try:
        return struct.pack('<' + 'f' * len(values), *values)
    except (OverflowError, struct.error) as error:
        raise ValueError('vector values must fit float32') from error


@dataclass(frozen=True)
class SearchHit:
    key: bytes
    score: float
    payload: bytes


class Client:
    def __init__(self, host='127.0.0.1', port=1234, timeout=5.0, token=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.token = os.environ.get('MEMORY_ENGINE_TOKEN') if token is None else token
        self._socket = None
        self._lock = threading.RLock()

    def connect(self):
        with self._lock:
            if self._socket is None:
                self._socket = socket.create_connection((self.host, self.port), self.timeout)
                if self.token:
                    try:
                        self._socket.sendall(encode_request(('auth', self.token)))
                        if self._response() != b'OK':
                            raise ProtocolError('unexpected authentication response')
                    except Exception:
                        self.close()
                        raise
        return self

    def close(self):
        with self._lock:
            if self._socket is not None:
                self._socket.close()
                self._socket = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *_):
        self.close()

    def _read(self, size):
        result = bytearray()
        while len(result) < size:
            chunk = self._socket.recv(size - len(result))
            if not chunk:
                raise ConnectionError('server closed connection; command outcome may be unknown')
            result += chunk
        return bytes(result)

    def _response(self):
        size, = struct.unpack('<I', self._read(4))
        if not 0 < size <= MAX_MESSAGE:
            raise ProtocolError('invalid response length')
        return decode_response(self._read(size))

    def execute(self, *args):
        frame = encode_request(args)
        with self._lock:
            try:
                self.connect()
                self._socket.sendall(frame)
                return self._response()
            except (OSError, ConnectionError, ProtocolError):
                self.close()
                raise

    def ping(self):
        return self.execute('ping')

    def set(self, key, value):
        return self.execute('set', key, value)

    def get(self, key):
        return self.execute('get', key)

    def delete(self, key):
        return self.execute('del', key)

    def keys(self):
        return self.execute('keys')

    def expire(self, key, milliseconds):
        return self.execute('pexpire', key, milliseconds)

    def ttl(self, key):
        return self.execute('pttl', key)

    def zadd(self, key, score, member):
        return self.execute('zadd', key, score, member)

    def zscore(self, key, member):
        return self.execute('zscore', key, member)

    def zremove(self, key, member):
        return self.execute('zrem', key, member)

    def zquery(self, key, score, member='', offset=0, limit=20):
        return self.execute('zquery', key, score, member, offset, limit)

    def vector_set(self, key, namespace, vector, payload=b'', ttl_ms=-1):
        return self.execute('vset', key, namespace, pack_vector(vector), payload, ttl_ms)

    def vector_get(self, key):
        result = self.execute('vget', key)
        if result is None:
            return None
        namespace, payload, vector = result
        return {'namespace': namespace, 'payload': payload,
                'vector': list(struct.unpack('<' + 'f' * (len(vector) // 4), vector))}

    def vector_search(self, namespace, vector, k=5, min_score=-1.0, *, mode='exact', ef=None):
        """Search one namespace. HNSW requires a server started with --hnsw."""
        args = ['vsearch', namespace, pack_vector(vector), k, min_score]
        if mode == 'hnsw':
            args.append(mode)
            if ef is not None:
                args.append(ef)
        elif mode != 'exact' or ef is not None:
            raise ValueError("choose mode='exact' or mode='hnsw'; ef applies only to HNSW")
        # The default request is compatible with exact-only server versions.
        rows = self.execute(*args)
        return [SearchHit(*row) for row in rows]
