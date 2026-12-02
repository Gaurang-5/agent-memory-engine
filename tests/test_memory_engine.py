#!/usr/bin/env python3
import argparse
import json
import math
import os
from pathlib import Path
import random
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from memory_engine import Client, HashEmbedder, MemoryStore, SemanticCache, ServerError, ProtocolError
from memory_engine.agent import MemoryAgent, OfflineModel
from memory_engine.client import decode_response, encode_request, pack_vector
from memory_engine.local_server import local_server


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.aof = str(Path(cls.directory.name) / 'main.aof')
        cls.server = local_server(SERVER, cls.aof)
        cls.port, _ = cls.server.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)
        cls.directory.cleanup()

    def setUp(self):
        self.client = Client(port=self.port)
        self.addCleanup(self.client.close)
        self.scope = self._testMethodName

    def test_binary_python_client(self):
        self.client.set(b'\x00binary', b'\xff\x00data')
        self.assertEqual(self.client.get(b'\x00binary'), b'\xff\x00data')
        self.assertEqual(self.client.delete(b'\x00binary'), 1)
        self.assertEqual(self.client.ping(), b'PONG')
        self.assertEqual(self.client.zadd(self.scope, 2.5, 'member'), 1)
        self.assertEqual(self.client.zscore(self.scope, 'member'), 2.5)
        self.assertEqual(self.client.zquery(self.scope, 0), [b'member', 2.5])
        self.assertEqual(self.client.zremove(self.scope, 'member'), 1)

    def test_vector_roundtrip_and_ties(self):
        for name, vector in [('b', [3, 4]), ('a', [3, 4]), ('c', [-3, -4])]:
            self.client.vector_set(self.scope + name, self.scope, vector, b'\x00payload')
        item = self.client.vector_get(self.scope + 'a')
        self.assertEqual(item['payload'], b'\x00payload')
        self.assertAlmostEqual(item['vector'][0], 0.6, places=6)
        hits = self.client.vector_search(self.scope, [3, 4], k=2)
        self.assertEqual([h.key for h in hits], [(self.scope + c).encode() for c in 'ab'])
        self.assertAlmostEqual(hits[0].score, 1.0)
        self.assertEqual(len(self.client.vector_search(self.scope, [3, 4], min_score=1)), 2)
        self.assertEqual(self.client.vector_search('missing-scope', [1, 2]), [])

    def test_vectors_match_python_reference(self):
        rng = random.Random(131)
        rows = {f'{self.scope}:{i}': [rng.uniform(-1, 1) for _ in range(24)] for i in range(200)}
        for key, vector in rows.items():
            self.client.vector_set(key, self.scope, vector, key)
        for _ in range(15):
            query = [rng.uniform(-1, 1) for _ in range(24)]
            def score(v):
                return sum(a*b for a,b in zip(v,query)) / math.sqrt(sum(a*a for a in v)*sum(b*b for b in query))
            expected = sorted(rows, key=lambda key: (-score(rows[key]), key))[:7]
            hits = self.client.vector_search(self.scope, query, k=7)
            self.assertEqual([h.key.decode() for h in hits], expected)
            for hit in hits:
                self.assertAlmostEqual(hit.score, score(rows[hit.key.decode()]), places=6)

    def test_invalid_vectors_and_dimension(self):
        for blob in [b'', b'abc', struct.pack('<f', 0), struct.pack('<f', float('nan')),
                     struct.pack('<f', float('inf')), b'x' * (4097*4)]:
            with self.assertRaises(ServerError):
                self.client.execute('vset', 'invalid', self.scope, blob, '', -1)
        self.client.vector_set(self.scope, self.scope, [1, 0], '')
        with self.assertRaises(ServerError):
            self.client.vector_set(self.scope+'2', self.scope, [1, 0, 0], '')
        with self.assertRaises(ServerError):
            self.client.vector_search(self.scope, [1, 0, 0])
        with self.assertRaises(ServerError):
            self.client.vector_set(self.scope, 'another', [1, 0], '')
        self.client.set(self.scope+'str', 'text')
        with self.assertRaises(ServerError):
            self.client.vector_set(self.scope+'str', self.scope, [1, 0], '')
        for k, threshold in [(0, 0), (1001, 0), (1, 1.1), (1, -1.1)]:
            with self.assertRaises(ServerError):
                self.client.vector_search(self.scope, [1, 0], k, threshold)
        self.assertEqual(self.client.ping(), b'PONG')

    def test_namespace_and_vector_expiry(self):
        self.client.vector_set(self.scope, self.scope, [1, 0], 'first', ttl_ms=20)
        self.client.vector_set(self.scope+'other', self.scope+'other', [1, 0], 'secret')
        self.assertEqual(len(self.client.vector_search(self.scope, [1, 0])), 1)
        time.sleep(.04)
        self.assertEqual(self.client.vector_search(self.scope, [1, 0]), [])
        self.assertIsNone(self.client.vector_get(self.scope))
        # Once all records expire, a namespace can be reused with a new dimension.
        self.client.vector_set(self.scope, self.scope, [1, 0, 0], 'new')
        self.assertEqual(self.client.vector_get(self.scope)['payload'], b'new')

    def test_memory_scope_update_and_forget(self):
        embedder = HashEmbedder()
        memory = MemoryStore(self.client, embedder, 'alice', self.scope)
        other = MemoryStore(self.client, embedder, 'bob', self.scope)
        memory.remember('Python examples for TCP', memory_id='preference')
        self.assertEqual(memory.recall('Python TCP')[0].id, 'preference')
        self.assertEqual(other.recall('Python TCP'), [])
        self.assertFalse(other.forget('preference'))
        memory.remember('Short Python examples for TCP', memory_id='preference')
        self.assertEqual(memory.get('preference')['text'], 'Short Python examples for TCP')
        self.assertTrue(memory.forget('preference'))
        self.assertIsNone(memory.get('preference'))

    def test_cache_hits_context_and_models(self):
        embedder = HashEmbedder()
        options = dict(user='alice', model='model-v1', system_prompt='brief', namespace=self.scope)
        cache = SemanticCache(self.client, embedder, **options)
        calls = []
        def generate(prompt):
            calls.append(prompt)
            return 'TCP answer'
        self.assertFalse(cache.answer('Explain TCP briefly', generate, cacheable=True).hit)
        keys_before = len(self.client.keys())
        self.assertTrue(cache.answer('Briefly explain TCP', generate, cacheable=True).hit)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(self.client.keys()), keys_before)  # Never write hits back as new truth.
        self.assertIsNone(cache.lookup('Explain TCP briefly', context='different conversation'))
        for field in ['user', 'model', 'system_prompt', 'namespace']:
            changed = dict(options, **{field: 'different'})
            self.assertIsNone(SemanticCache(self.client, embedder, **changed).lookup('Explain TCP briefly'))
        self.assertTrue(cache.invalidate('Explain TCP briefly'))
        self.assertIsNone(cache.lookup('Explain TCP briefly'))

    def test_cache_expiry_and_bypass(self):
        cache = SemanticCache(self.client, HashEmbedder(), user='a', model='m', system_prompt='',
                              namespace=self.scope, ttl_ms=20)
        cache.store('TCP', 'answer')
        time.sleep(.04)
        self.assertIsNone(cache.lookup('TCP'))
        for _ in range(2):
            self.assertFalse(cache.answer('change my settings', lambda _: 'done').hit)
        self.assertEqual(cache.stats['bypasses'], 2)
        self.assertEqual(cache.stats['model_calls'], 2)

    def test_cache_rejects_negation_numbers_and_verifier(self):
        class SameVector:
            identity = 'adversarial-identical-embeddings'
            def embed(self, text): return [1.0, 0.0]
        cache = SemanticCache(self.client, SameVector(), user='a', model='m', system_prompt='',
                              namespace=self.scope)
        cache.store('Enable access for 10 users', 'answer')
        self.assertIsNone(cache.lookup('Do not enable access for 10 users'))
        self.assertIsNone(cache.lookup('Enable access for 100 users'))
        cache.store('Cancel my order', 'cancelled')
        self.assertIsNone(cache.lookup("Don't cancel my order"))
        verified = SemanticCache(self.client, SameVector(), user='a', model='m', system_prompt='',
                                 namespace=self.scope, verifier=lambda *_: False)
        self.assertIsNone(verified.lookup('Allow access for 10 users'))

    def test_agent_tool_loop(self):
        memory = MemoryStore(self.client, HashEmbedder(), 'agent', self.scope)
        memory.remember('I prefer short Python TCP examples', memory_id='style')
        result = MemoryAgent(memory, OfflineModel()).ask('Python TCP examples')
        self.assertIn('[style]', result.answer)
        self.assertEqual(result.trace[0]['tool'], 'recall_memory')
        self.assertEqual(result.model_calls, 2)
        class MaliciousModel:
            def chat(self, messages, tools=None):
                return {'role':'assistant', 'tool_calls':[{'function':{
                    'name':'delete_all', 'arguments':{}}}]}
        with self.assertRaisesRegex(RuntimeError, 'step limit'):
            MemoryAgent(memory, MaliciousModel(), max_steps=2).ask('hello')
        self.assertIsNotNone(memory.get('style'))
        class BrokenModel:
            def chat(self, messages, tools=None):
                return {'tool_calls': [None]}
        with self.assertRaisesRegex(RuntimeError, 'malformed tool call'):
            MemoryAgent(memory, BrokenModel()).ask('hello')


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.aof = str(Path(self.directory.name) / 'data.aof')

    def test_recovery_after_sigkill(self):
        with local_server(SERVER, self.aof, allow_sigkill=True) as (port, process):
            with Client(port=port) as client:
                client.set('name', b'hello\x00world')
                client.zadd('ranking', 4.5, 'alice')
                client.vector_set('v', 'memories', [1, 2, 3], 'payload')
                client.set('deleted', 'x')
                client.delete('deleted')
                client.set('ephemeral', 'x')
                client.expire('ephemeral', 30)
                process.kill()
        time.sleep(.05)
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                self.assertEqual(client.get('name'), b'hello\x00world')
                self.assertEqual(client.zscore('ranking', 'alice'), 4.5)
                self.assertEqual(client.vector_search('memories', [1, 2, 3])[0].payload, b'payload')
                self.assertIsNone(client.get('deleted'))
                self.assertIsNone(client.get('ephemeral'))
                client.set('after-restart', 'works')
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                self.assertEqual(client.get('after-restart'), b'works')

    def test_ttl_history_does_not_resurrect_updated_values(self):
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                client.set('key', 'old')
                client.expire('key', 150)
                client.set('key', 'updated-before-expiry')
                client.set('kept', 'value')
                client.expire('kept', 150)
                client.expire('kept', -1)
        time.sleep(.2)
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                self.assertIsNone(client.get('key'))
                self.assertEqual(client.get('kept'), b'value')
                self.assertEqual(client.ttl('kept'), -1)

    def test_recreate_after_expiration_with_other_type(self):
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                client.set('key', 'old')
                client.expire('key', 0)
                client.vector_set('key', 'ns', [1, 0], 'new')
                client.vector_set('dims', 'oldns', [1, 0], 'old', 0)
                client.vector_set('dims', 'oldns', [1, 0, 0], 'new')
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                self.assertEqual(client.vector_get('key')['payload'], b'new')
                self.assertEqual(len(client.vector_get('dims')['vector']), 3)

    def test_partial_tail_recovery(self):
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                client.set('safe', 'data')
        good_size = Path(self.aof).stat().st_size
        for tail in [b'\x01\x02', struct.pack('<II', 30, 42)+b'partial']:
            with open(self.aof, 'ab') as file:
                file.write(tail)
            with local_server(SERVER, self.aof) as (port, _):
                with Client(port=port) as client:
                    self.assertEqual(client.get('safe'), b'data')
                    self.assertEqual(Path(self.aof).stat().st_size, good_size)

    def test_checksum_and_bad_header_refused(self):
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                client.set('safe', 'data')
        original = Path(self.aof).read_bytes()
        for data in [original[:-1] + bytes([original[-1] ^ 1]), b'garbage']:
            Path(self.aof).write_bytes(data)
            result = subprocess.run([SERVER, '--aof', self.aof, '--port', '0'],
                                    capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'AOF:', result.stderr)
            self.assertEqual(Path(self.aof).read_bytes(), data)

    def test_exclusive_lock_and_failed_commands_not_logged(self):
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                client.set('key', 'value')
                before = Path(self.aof).stat().st_size
                with self.assertRaises(ServerError):
                    client.zadd('key', 1, 'invalid-type')
                self.assertEqual(Path(self.aof).stat().st_size, before)
            result = subprocess.run([SERVER, '--aof', self.aof, '--port', '0'], capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'locked', result.stderr)

    def test_memory_and_cache_survive_restart(self):
        for run in range(2):
            with local_server(SERVER, self.aof) as (port, _):
                with Client(port=port) as client:
                    embedder = HashEmbedder()
                    memory = MemoryStore(client, embedder, 'user')
                    cache = SemanticCache(client, embedder, user='user', model='m', system_prompt='s')
                    if run == 0:
                        memory.remember('Python TCP examples', memory_id='saved')
                        cache.store('Explain TCP briefly', 'cached answer')
                    else:
                        self.assertEqual(memory.recall('Python TCP')[0].id, 'saved')
                        self.assertEqual(cache.lookup('Briefly explain TCP').answer, 'cached answer')
                        memory.forget('saved')
                        cache.invalidate('Explain TCP briefly')
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                self.assertIsNone(MemoryStore(client, HashEmbedder(), 'user').get('saved'))


class HnswTests(unittest.TestCase):
    def test_modes_and_parameters(self):
        v = pack_vector([1, 0])
        with local_server(SERVER) as (port, _), Client(port=port) as client:
            client.vector_set('point', 'ns', [1, 0])
            self.assertEqual(client.execute('vsearch', 'ns', v, 1, -1, 'exact'),
                             client.execute('vsearch', 'ns', v, 1, -1))
            with self.assertRaises(ServerError):
                client.vector_search('ns', [1, 0], mode='hnsw')
        with local_server(SERVER, extra_args=['--hnsw']) as (port, _), Client(port=port) as client:
            for args in [('hnsw', 4), ('hnsw', 4097), ('hnsw', 'NaN'), ('exact', 5), ('unknown',)]:
                with self.subTest(args=args), self.assertRaises(ServerError):
                    client.execute('vsearch', 'ns', v, 5, -1, *args)
            client.vector_set('point', 'ns', [1, 0])
            with self.assertRaises(ServerError):
                client.vector_search('ns', [1, 0, 0], mode='hnsw')
            self.assertEqual(client.vector_search('missing', [1, 0], mode='hnsw'), [])

    def test_index_scores_scope_and_slot_reuse(self):
        rng = random.Random(831)
        with local_server(SERVER, extra_args=['--hnsw']) as (port, _), Client(port=port) as client:
            keys = [f'point-{i}'.encode() for i in range(300)]
            for key in keys:
                client.vector_set(key, 'items', [rng.uniform(-1, 1) for _ in range(8)], key)
            query = [rng.uniform(-1, 1) for _ in range(8)]
            client.vector_set('private', 'other', query, 'private')
            for key in keys[::2]:
                client.delete(key)
            for i in range(170):
                client.vector_set(f'new-{i}', 'items', [rng.uniform(-1, 1) for _ in range(8)], 'new')
            binary_key = b'\xff\x00edited'
            client.vector_set(binary_key, 'items', [-v for v in query], 'old')
            client.vector_set(binary_key, 'items', query, 'updated')
            exact = client.vector_search('items', query, k=400)
            by_key = {h.key: h for h in exact}
            self.assertEqual(len(by_key), 321)
            rows = client.vector_search('items', query, k=10, min_score=0.4, mode='hnsw', ef=128)
            self.assertEqual(rows[0].key, binary_key)
            self.assertEqual(rows[0].payload, b'updated')
            self.assertEqual(rows, sorted(rows, key=lambda hit: (-hit.score, hit.key)))
            self.assertEqual(len({row.key for row in rows}), 10)
            for row in rows:
                self.assertEqual(row, by_key[row.key])
                self.assertGreaterEqual(row.score, 0.4)

    def test_forget_expiry_and_restart(self):
        # Start with an exact-only log, turn indexing on, then reopen in both modes.
        with tempfile.TemporaryDirectory() as tmp:
            aof = Path(tmp) / 'memories.aof'
            embedder = HashEmbedder()
            with local_server(SERVER, aof) as (port, _), Client(port=port) as client:
                memory = MemoryStore(client, embedder, 'alice')
                memory.remember('TCP examples in Python', memory_id='forgotten')
                memory.remember('TCP examples in C++', memory_id='retained')
            with local_server(SERVER, aof, extra_args=['--hnsw'], allow_sigkill=True) as (port, process):
                with Client(port=port) as client:
                    memory = MemoryStore(client, embedder, 'alice', search_mode='hnsw')
                    self.assertEqual({m.id for m in memory.recall('TCP')}, {'retained', 'forgotten'})
                    self.assertTrue(memory.forget('forgotten'))
                    self.assertEqual([m.id for m in memory.recall('TCP')], ['retained'])
                    client.vector_set('short-lived', 'expiry', [1, 0])
                    client.expire('short-lived', 0)
                    self.assertEqual(client.vector_search('expiry', [1, 0], mode='hnsw'), [])
                    client.vector_set('replacement', 'expiry', [0, 0, 1], 'new dimension')
                    process.kill()
                    process.wait(timeout=5)
            for mode in ['hnsw', 'exact']:
                flags = ['--hnsw'] if mode == 'hnsw' else []
                with local_server(SERVER, aof, extra_args=flags) as (port, _), Client(port=port) as client:
                    memory = MemoryStore(client, embedder, 'alice', search_mode=mode)
                    self.assertEqual([m.id for m in memory.recall('TCP')], ['retained'])
                    self.assertEqual(client.vector_search('expiry', [0, 0, 1], mode=mode)[0].payload,
                                     b'new dimension')


class HardeningTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.aof = str(Path(self.directory.name) / 'protected.aof')
        self.env = dict(os.environ, ENGINE_TEST_TOKEN='test-secret-for-regression')

    def test_authentication_clients_and_log(self):
        with local_server(SERVER, self.aof, extra_args=['--auth-env', 'ENGINE_TEST_TOKEN'], env=self.env) as (port, _):
            with Client(port=port, token='') as unauthorized:
                with self.assertRaises(ServerError) as caught:
                    unauthorized.set('denied', 'data')
                self.assertEqual(caught.exception.code, 5)
                unauthorized.execute('auth', self.env['ENGINE_TEST_TOKEN'])
                self.assertIsNone(unauthorized.get('denied'))
                with self.assertRaises(ServerError):
                    unauthorized.execute('auth', 'wrong')
                with self.assertRaises(ServerError):
                    unauthorized.ping()
            wrong = Client(port=port, token='wrong')
            with self.assertRaises(ServerError):
                wrong.connect()
            self.assertIsNone(wrong._socket)
            with Client(port=port, token=self.env['ENGINE_TEST_TOKEN']) as client:
                client.set('allowed', 'data')
                self.assertEqual(client.get('allowed'), b'data')
            binary = str(Path(SERVER).parent / 'client')
            result = subprocess.run([binary, '--port', str(port), '--auth-env', 'ENGINE_TEST_TOKEN', 'ping'],
                                    env=self.env, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b'PONG', result.stdout)
        self.assertNotIn(self.env['ENGINE_TEST_TOKEN'].encode(), Path(self.aof).read_bytes())
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port, token='') as client:
                self.assertEqual(client.get('allowed'), b'data')

    def test_connection_limit_and_required_configuration(self):
        with local_server(SERVER, extra_args=['--max-clients', '1']) as (port, _):
            with Client(port=port) as first:
                self.assertEqual(first.ping(), b'PONG')
                with socket.create_connection(('127.0.0.1', port), timeout=2) as second:
                    self.assertEqual(second.recv(1), b'')
            time.sleep(.03)
            with Client(port=port) as replacement:
                self.assertEqual(replacement.ping(), b'PONG')
        env = dict(os.environ)
        env.pop('MEMORY_ENGINE_TOKEN', None)
        env.pop('MISSING_TEST_TOKEN', None)
        for args in [['--auth-env', 'MISSING_TEST_TOKEN'], ['--host', '0.0.0.0'], ['--max-clients', '0']]:
            result = subprocess.run([SERVER, *args], env=env, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 2)

    def test_recovery_tool(self):
        tool = str(Path(__file__).resolve().parents[1] / 'tools' / 'aof_tool.py')
        def inspect(*args):
            return subprocess.run([sys.executable, tool, self.aof, *args], capture_output=True, timeout=5)
        with local_server(SERVER, self.aof) as (port, _):
            with Client(port=port) as client:
                client.set('recover', 'value')
            self.assertEqual(inspect().returncode, 1)  # Server owns the file lock.
        good = Path(self.aof).read_bytes()
        Path(self.aof).write_bytes(good + b'partial')
        copy = str(Path(self.directory.name) / 'recovered.aof')
        result = inspect('--recover-to', copy)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)['incomplete_tail'])
        self.assertEqual(Path(copy).read_bytes(), good)
        self.assertEqual(Path(self.aof).read_bytes(), good + b'partial')
        self.assertEqual(inspect('--recover-to', copy).returncode, 1)
        with local_server(SERVER, copy) as (port, _):
            with Client(port=port) as client:
                self.assertEqual(client.get('recover'), b'value')
        Path(self.aof).write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
        self.assertEqual(inspect().returncode, 1)


class CodecTests(unittest.TestCase):
    def test_malformed_response(self):
        for data in [b'', b'\x06', b'\x03\x00', b'\x02\xff\xff\xff\xff', b'\x00trailing',
                     b'\x05\xff\xff\xff\xff']:
            with self.assertRaises(ProtocolError):
                decode_response(data)

    def test_input_checks(self):
        for vector in [[], [0, 0], [float('inf')], [1e100], [1]*4097]:
            with self.assertRaises(ValueError):
                pack_vector(vector)
        with self.assertRaises(TypeError):
            encode_request([object()])
        with self.assertRaises(ValueError):
            encode_request([b'x' * (32 << 20)])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--server', required=True)
    args, remaining = parser.parse_known_args()
    SERVER = str(Path(args.server).resolve())
    unittest.main(argv=[__file__, *remaining], verbosity=2)
