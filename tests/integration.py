#!/usr/bin/env python3
"""Exercise the actual TCP server using an independent binary protocol client."""
import argparse
import concurrent.futures
import contextlib
import os
import random
import select
import signal
import socket
import struct
import subprocess
import tempfile
import time
import unittest

MAX_MESSAGE = 32 << 20


def request(*args):
    parts = [a if isinstance(a, bytes) else str(a).encode() for a in args]
    body = struct.pack('<I', len(parts))
    body += b''.join(struct.pack('<I', len(p)) + p for p in parts)
    return struct.pack('<I', len(body)) + body


def read_exact(sock, size):
    result = bytearray()
    while len(result) < size:
        chunk = sock.recv(size - len(result))
        if not chunk:
            raise EOFError('connection closed')
        result.extend(chunk)
    return bytes(result)


class Error:
    def __init__(self, code, message):
        self.code, self.message = code, message

    def __repr__(self):
        return f'Error({self.code}, {self.message!r})'


def response(sock):
    size, = struct.unpack('<I', read_exact(sock, 4))
    assert 0 < size <= MAX_MESSAGE, size
    data = read_exact(sock, size)
    pos = 0

    def number(fmt):
        nonlocal pos
        value, = struct.unpack_from('<' + fmt, data, pos)
        pos += struct.calcsize('<' + fmt)
        return value

    def string():
        nonlocal pos
        length = number('I')
        assert pos + length <= len(data)
        value = data[pos:pos + length]
        pos += length
        return value

    def value():
        tag = number('B')
        if tag == 0:
            return None
        if tag == 1:
            return Error(number('I'), string())
        if tag == 2:
            return string()
        if tag == 3:
            return number('q')
        if tag == 4:
            return number('d')
        if tag == 5:
            return [value() for _ in range(number('I'))]
        raise AssertionError(f'unknown tag {tag}')

    result = value()
    assert pos == len(data), (pos, len(data))
    return result


@contextlib.contextmanager
def running_server(*args):
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen([SERVER, '--port', '0', *args], stdout=subprocess.PIPE,
                                   stderr=errors)
        try:
            ready, _, _ = select.select([process.stdout], [], [], 5)
            if not ready:
                raise AssertionError('server did not announce readiness')
            line = process.stdout.readline().decode()
            if not line.startswith('Listening on 127.0.0.1:'):
                errors.seek(0)
                raise AssertionError(f'server startup failed: {line!r} {errors.read().decode()}')
            yield int(line.strip().rsplit(':', 1)[1]), process
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise AssertionError('server did not finish shutdown')
            process.stdout.close()
            errors.seek(0)
            diagnostics = errors.read().decode()
            if process.returncode != 0 or 'Sanitizer' in diagnostics or 'runtime error:' in diagnostics:
                raise AssertionError(f'server exit {process.returncode}: {diagnostics}')


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = running_server()
        cls.port, cls.process = cls.context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.context.__exit__(None, None, None)

    def connect(self, port=None):
        sock = socket.create_connection(('127.0.0.1', port or self.port), timeout=5)
        self.addCleanup(sock.close)
        return sock

    def setUp(self):
        self.sock = self.connect()
        self.prefix = self._testMethodName

    def command(self, *args):
        self.sock.sendall(request(*args))
        return response(self.sock)

    def test_strings_binary_and_delete(self):
        key = self.prefix.encode() + b'\x00\xff'
        self.assertIsNone(self.command('GET', key))
        self.assertIsNone(self.command('SET', key, b'hello\x00world\xff'))
        self.assertEqual(self.command('GET', key), b'hello\x00world\xff')
        self.assertIsNone(self.command('set', key, b''))
        self.assertEqual(self.command('get', key), b'')
        self.assertEqual(self.command('del', key), 1)
        self.assertEqual(self.command('del', key), 0)
        self.assertEqual(self.command('ping'), b'PONG')

    def test_keys(self):
        for i in range(40):
            self.command('set', f'{self.prefix}:{i}', i)
        keys = self.command('keys')
        self.assertIsInstance(keys, list)
        self.assertEqual(len(keys), len(set(keys)))
        for i in range(40):
            self.assertIn(f'{self.prefix}:{i}'.encode(), keys)

    def test_sorted_sets(self):
        key = self.prefix
        self.assertEqual(self.command('zquery', key, 0, '', 0, 10), [])
        self.assertIsNone(self.command('zscore', key, 'missing'))
        self.assertEqual(self.command('zrem', key, 'missing'), 0)
        for name, score in [('bob', 2), ('alice', 1), ('carol', 2), ('dan', 3)]:
            self.assertEqual(self.command('zadd', key, score, name), 1)
        self.assertEqual(self.command('zquery', key, 0, '', 0, 8),
                         [b'alice', 1.0, b'bob', 2.0, b'carol', 2.0, b'dan', 3.0])
        self.assertEqual(self.command('zquery', key, 2, 'carol', -1, 2), [b'bob', 2.0])
        self.assertEqual(self.command('zadd', key, 5, 'alice'), 0)
        self.assertEqual(self.command('zscore', key, 'alice'), 5.0)
        for offset in [-(2**63), 2**63 - 1]:
            self.assertEqual(self.command('zquery', key, 0, '', offset, 10), [])
        self.assertEqual(self.command('zrem', key, 'bob'), 1)
        self.assertIsNone(self.command('zscore', key, 'bob'))

    def test_randomized_sorted_set(self):
        rng = random.Random(42)
        model = {}
        for _ in range(1200):
            name = f'm{rng.randrange(120)}'
            if rng.randrange(3):
                score = rng.randrange(-30, 30)
                self.assertEqual(self.command('zadd', self.prefix, score, name), int(name not in model))
                model[name] = score
            else:
                self.assertEqual(self.command('zrem', self.prefix, name), int(name in model))
                model.pop(name, None)
        expected = []
        for name, score in sorted(model.items(), key=lambda pair: (pair[1], pair[0])):
            expected.extend([name.encode(), float(score)])
        self.assertEqual(self.command('zquery', self.prefix, -1000, '', 0, 1000), expected)

    def test_type_and_argument_errors(self):
        self.command('set', self.prefix, 'value')
        for args in [('zadd', self.prefix, 1, 'x'), ('zrem', self.prefix, 'x'),
                     ('zscore', self.prefix, 'x'), ('zquery', self.prefix, 0, '', 0, 2)]:
            self.assertEqual(self.command(*args).code, 3)
        self.command('zadd', self.prefix + ':z', 1, 'x')
        for args in [('get', self.prefix + ':z'), ('set', self.prefix + ':z', 'value')]:
            self.assertEqual(self.command(*args).code, 3)
        for args in [(), ('unknown',), ('get',), ('set', 'key')]:
            self.assertEqual(self.command(*args).code, 1)
        for value in ['', 'nan', 'inf', '-inf', '1e999', '1x', ' 1', b'1\x00x']:
            self.assertEqual(self.command('zadd', 'badscore', value, 'x').code, 4)
        for value in ['', '+', ' ', '1x', str(2**63), str(-(2**63)-1), b'1\x00']:
            self.assertEqual(self.command('pexpire', self.prefix, value).code, 4)

    def test_expiry_and_refresh(self):
        key = self.prefix
        self.assertEqual(self.command('pttl', key), -2)
        self.assertEqual(self.command('pexpire', key, 50), 0)
        self.command('set', key, 'value')
        self.assertEqual(self.command('pttl', key), -1)
        self.assertEqual(self.command('pexpire', key, 1000), 1)
        self.assertTrue(0 < self.command('pttl', key) <= 1000)
        self.command('pexpire', key, 60)
        time.sleep(0.12)
        self.assertIsNone(self.command('get', key))
        self.assertEqual(self.command('pttl', key), -2)
        self.command('set', key, 'again')
        self.command('pexpire', key, 20)
        self.command('pexpire', key, -1)  # Tutorial semantics: negative removes TTL.
        time.sleep(0.05)
        self.assertEqual(self.command('get', key), b'again')
        self.assertEqual(self.command('pttl', key), -1)

    def test_immediate_expiry_in_pipeline(self):
        # No event-loop timer pass can happen between these buffered commands.
        self.sock.sendall(b''.join(request(*args) for args in [
            ('set', self.prefix, 'old'), ('pexpire', self.prefix, 0),
            ('get', self.prefix), ('set', self.prefix, 'new'), ('pttl', self.prefix)]))
        self.assertEqual([response(self.sock) for _ in range(5)], [None, 1, None, None, -1])

    def test_expiry_sorted_set_and_large_ttl(self):
        self.command('zadd', self.prefix, 1, 'x')
        self.command('pexpire', self.prefix, 0)
        self.assertIsNone(self.command('zscore', self.prefix, 'x'))
        self.command('set', self.prefix, 'value')
        self.command('pexpire', self.prefix, 2**63 - 1)
        self.assertGreater(self.command('pttl', self.prefix), 2**62)
        self.assertEqual(self.command('del', self.prefix), 1)

    def test_fragmented_and_pipelined_requests(self):
        payload = request('set', self.prefix, 'fragmented')
        for byte in payload:
            self.sock.sendall(bytes([byte]))
        self.assertIsNone(response(self.sock))
        self.sock.sendall(request('get', self.prefix) * 500)
        self.assertEqual([response(self.sock) for _ in range(500)], [b'fragmented'] * 500)

    def test_large_value_and_backpressure(self):
        value = b'x\x00y\xff' * (512 * 1024)
        self.assertIsNone(self.command('set', self.prefix, value))
        self.sock.sendall(request('get', self.prefix) * 16)
        time.sleep(0.05)  # Leave output queued while another client makes progress.
        with self.connect() as other:
            other.sendall(request('ping'))
            self.assertEqual(response(other), b'PONG')
        for _ in range(16):
            self.assertEqual(response(self.sock), value)
        self.command('del', self.prefix)

    def test_concurrent_clients(self):
        def worker(i):
            with socket.create_connection(('127.0.0.1', self.port), timeout=5) as sock:
                key = f'{self.prefix}:{i}'
                for j in range(40):
                    sock.sendall(request('set', key, j) + request('get', key))
                    assert response(sock) is None
                    assert response(sock) == str(j).encode()
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as executor:
            list(executor.map(worker, range(32)))

    def test_background_large_set_deletion(self):
        self.sock.sendall(b''.join(request('zadd', self.prefix, i, f'm{i}') for i in range(3000)))
        for _ in range(3000):
            self.assertEqual(response(self.sock), 1)
        self.assertEqual(self.command('del', self.prefix), 1)
        self.assertEqual(self.command('ping'), b'PONG')
        self.assertEqual(self.command('zquery', self.prefix, 0, '', 0, 2), [])

    def test_oversize_response_is_error(self):
        # Each member fits in a frame; serializing both must stop at the response cap.
        name = b'a' * (17 << 20)
        self.assertEqual(self.command('zadd', self.prefix, 1, name), 1)
        self.assertEqual(self.command('zadd', self.prefix, 2, b'b' + name[1:]), 1)
        self.assertEqual(self.command('zquery', self.prefix, 0, '', 0, 4).code, 2)
        self.assertEqual(self.command('ping'), b'PONG')
        self.command('del', self.prefix)

    def test_malformed_frames_close_only_bad_client(self):
        bad_bodies = [b'', struct.pack('<I', 200001), struct.pack('<II', 1, 0xffffffff),
                      struct.pack('<I', 0) + b'garbage', b'\x01']
        frames = [struct.pack('<I', len(b)) + b for b in bad_bodies]
        frames += [struct.pack('<I', MAX_MESSAGE + 1)]
        for frame in frames:
            with self.connect() as bad:
                bad.sendall(frame)
                try:
                    self.assertEqual(bad.recv(1), b'')
                except ConnectionResetError:
                    pass
            self.assertEqual(self.command('ping'), b'PONG')

    def test_half_close_and_abrupt_disconnect(self):
        with self.connect() as half:
            half.sendall(request('ping') * 10)
            half.shutdown(socket.SHUT_WR)
            self.assertEqual([response(half) for _ in range(10)], [b'PONG'] * 10)
            self.assertEqual(half.recv(1), b'')
        self.command('set', self.prefix, b'x' * (2 << 20))
        for _ in range(10):
            with self.connect() as abrupt:
                abrupt.sendall(request('get', self.prefix) * 20)
                abrupt.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
        self.assertEqual(self.command('ping'), b'PONG')
        self.command('del', self.prefix)

    def test_idle_timeout(self):
        with running_server('--idle-ms', '150') as (port, _):
            with self.connect(port) as idle:
                time.sleep(0.3)
                self.assertEqual(idle.recv(1), b'')
            with self.connect(port) as active:
                active.sendall(request('ping'))
                self.assertEqual(response(active), b'PONG')

    def test_cli(self):
        def cli(*args):
            return subprocess.run([CLIENT, '--port', str(self.port), *args],
                                  capture_output=True, text=True, timeout=5)
        result = cli('SET', self.prefix, 'hello world')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(cli('GET', self.prefix).stdout, '"hello world"\n')
        self.assertEqual(cli('PING').stdout, '"PONG"\n')
        self.assertEqual(cli('unknown').returncode, 1)
        invalid = subprocess.run([CLIENT, '--port', '-1', 'ping'], capture_output=True)
        self.assertEqual(invalid.returncode, 2)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--server', required=True)
    parser.add_argument('--client', required=True)
    options, remaining = parser.parse_known_args()
    SERVER, CLIENT = os.path.abspath(options.server), os.path.abspath(options.client)
    unittest.main(argv=[__file__, *remaining], verbosity=2)
