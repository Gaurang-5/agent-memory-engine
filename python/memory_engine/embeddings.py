"""Embedders are outside the C++ process; the default is an explicit offline baseline."""
import hashlib
import json
import math
import re
import urllib.request
import urllib.error


class HashEmbedder:
    """Deterministic lexical feature hashing, NOT a trained semantic model."""
    def __init__(self, dimensions=256):
        if not 8 <= dimensions <= 4096:
            raise ValueError('dimensions must be between 8 and 4096')
        self.dimensions = dimensions
        self.identity = f'lexical-hash-v1:{dimensions}'

    def embed(self, text):
        tokens = re.findall(r"\w+", text.casefold())
        if not tokens:
            raise ValueError('text must contain at least one word')
        vector = [0.0] * self.dimensions
        for token in tokens:
            digest = hashlib.sha256(token.encode()).digest()
            vector[int.from_bytes(digest[:4], 'little') % self.dimensions] += 1 if digest[4] & 1 else -1
        norm = math.sqrt(sum(x*x for x in vector))
        if norm == 0:
            raise ValueError('text hashed to a zero vector')
        return [x / norm for x in vector]


def ollama_request(base_url, endpoint, body, timeout=120):
    request = urllib.request.Request(base_url.rstrip('/') + endpoint,
                                     data=json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f'Ollama HTTP {error.code}: {error.read(4096).decode(errors="replace")}') from error
    except urllib.error.URLError as error:
        raise RuntimeError('Cannot reach Ollama. Start Ollama and pull the selected models, '
                           'or use the offline demo.') from error


class OllamaEmbedder:
    def __init__(self, model, base_url='http://127.0.0.1:11434', revision=''):
        self.model, self.base_url = model, base_url
        # Pin an immutable model tag/digest or supply a revision when weights change.
        self.identity = f'ollama:{base_url}:{model}:{revision}'

    def embed(self, text):
        result = ollama_request(self.base_url, '/api/embed',
                                {'model': self.model, 'input': text, 'truncate': False})
        vectors = result.get('embeddings')
        if not isinstance(vectors, list) or len(vectors) != 1:
            raise RuntimeError('Ollama returned an invalid embedding response')
        return vectors[0]
