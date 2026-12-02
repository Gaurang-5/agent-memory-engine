"""Explicitly scoped response cache. Similarity is a candidate signal, not proof."""
from dataclasses import dataclass
import json
import re
from .memory import digest


@dataclass(frozen=True)
class CacheResult:
    answer: str
    hit: bool
    score: float | None = None
    matched_prompt: str | None = None


def conservative_guard(original, query):
    """Reject changed numbers and negation. This heuristic is not a correctness guarantee."""
    def sensitive(text):
        text = text.casefold().replace("\u2019", "'")
        words = set(re.findall(r"\w+", text))
        negative = bool(words & {'not', 'no', 'never', 'without', 'cannot'} or "n't" in text)
        restrictive_action = bool(words & {'disable', 'disabled', 'deny', 'denied',
                                             'cancel', 'delete', 'remove', 'stop'})
        numbers = sorted(re.findall(r'\d+(?:\.\d+)?', text))
        return negative, restrictive_action, numbers
    return sensitive(original) == sensitive(query)


class SemanticCache:
    def __init__(self, client, embedder, *, user, model, system_prompt,
                 threshold=0.95, ttl_ms=300000, namespace='answers', verifier=None):
        if not user or not model or not namespace:
            raise ValueError('user, model and namespace are required')
        if not -1 <= threshold <= 1 or ttl_ms <= 0:
            raise ValueError('invalid threshold or TTL')
        self.client, self.embedder = client, embedder
        self.base_scope = [user, model, system_prompt, namespace, embedder.identity]
        self.threshold, self.ttl_ms, self.verifier = threshold, ttl_ms, verifier
        self.stats = {'hits': 0, 'misses': 0, 'bypasses': 0, 'model_calls': 0, 'rejected_candidates': 0}

    def _scope(self, context):
        return 'cache:' + digest([self.base_scope, context])

    def lookup(self, prompt, *, context=''):
        scope = self._scope(context)
        hits = self.client.vector_search(scope, self.embedder.embed(prompt), 5, self.threshold)
        for hit in hits:
            record = json.loads(hit.payload)
            accepted = (record['prompt'] == prompt or conservative_guard(record['prompt'], prompt)) and (
                self.verifier is None or self.verifier(record['prompt'], prompt, record['answer']))
            if accepted:
                self.stats['hits'] += 1
                return CacheResult(record['answer'], True, hit.score, record['prompt'])
            self.stats['rejected_candidates'] += 1
        self.stats['misses'] += 1
        return None

    def store(self, prompt, answer, *, context=''):
        scope = self._scope(context)
        key = scope + ':' + digest(prompt)
        payload = json.dumps({'prompt': prompt, 'answer': answer}, allow_nan=False)
        self.client.vector_set(key, scope, self.embedder.embed(prompt), payload, self.ttl_ms)

    def invalidate(self, prompt, *, context=''):
        return bool(self.client.delete(self._scope(context) + ':' + digest(prompt)))

    def answer(self, prompt, generate, *, context='', cacheable=False):
        # Callers must opt in only for stable, side-effect-free answers.
        if cacheable:
            hit = self.lookup(prompt, context=context)
            if hit is not None:
                return hit
        else:
            self.stats['bypasses'] += 1
        self.stats['model_calls'] += 1
        answer = generate(prompt)
        if not isinstance(answer, str):
            raise TypeError('generator must return a string')
        if cacheable:
            self.store(prompt, answer, context=context)
        return CacheResult(answer, False)
