import hashlib
import json
import time
import uuid
from dataclasses import dataclass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class Memory:
    id: str
    text: str
    score: float
    metadata: dict


class MemoryStore:
    def __init__(self, client, embedder, user, namespace='assistant', *, search_mode='exact', ef=None):
        if not user or not namespace:
            raise ValueError('user and namespace must be explicit')
        self.client, self.embedder = client, embedder
        self.search_mode, self.ef = search_mode, ef
        self.scope = 'memory:' + digest([user, namespace, embedder.identity])

    def _key(self, memory_id):
        return self.scope + ':' + digest(str(memory_id))

    def remember(self, text, *, memory_id=None, ttl_ms=-1, metadata=None):
        if not isinstance(text, str) or not text.strip():
            raise ValueError('memory text is required')
        memory_id = memory_id or uuid.uuid4().hex
        record = {'id': memory_id, 'text': text, 'metadata': metadata or {}, 'created_at': time.time()}
        self.client.vector_set(self._key(memory_id), self.scope, self.embedder.embed(text),
                               json.dumps(record, allow_nan=False), ttl_ms)
        return memory_id

    def recall(self, query, k=5, min_score=0.0):
        hits = self.client.vector_search(self.scope, self.embedder.embed(query), k, min_score,
                                         mode=self.search_mode, ef=self.ef)
        memories = []
        for hit in hits:
            record = json.loads(hit.payload)
            memories.append(Memory(record['id'], record['text'], hit.score, record['metadata']))
        return memories

    def forget(self, memory_id):
        return bool(self.client.delete(self._key(memory_id)))

    def get(self, memory_id):
        result = self.client.vector_get(self._key(memory_id))
        return None if result is None else json.loads(result['payload'])
