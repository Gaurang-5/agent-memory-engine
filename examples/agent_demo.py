#!/usr/bin/env python3
"""Run a scripted walkthrough or a terminal agent against the memory engine."""
import argparse
from contextlib import nullcontext
import json

from memory_engine import Client, HashEmbedder, MemoryStore, OllamaEmbedder, SemanticCache, ServerError, ProtocolError
from memory_engine.agent import MemoryAgent, OfflineModel, OllamaModel
from memory_engine.local_server import local_server


def run(args, port):
    embedder = OllamaEmbedder(args.embedding_model, args.ollama_url) if args.ollama else HashEmbedder()
    model = OllamaModel(args.ollama, args.ollama_url) if args.ollama else OfflineModel()
    print('C++ Memory Engine for AI Agents')
    print('Mode:', f'Ollama ({args.ollama})' if args.ollama else
          'OFFLINE: lexical embeddings + scripted model; no trained AI model is running')
    with Client(port=port, timeout=30) as client:
        memory = MemoryStore(client, embedder, args.user, search_mode='hnsw' if args.hnsw else 'exact')
        agent = MemoryAgent(memory, model)
        cache = SemanticCache(client, embedder, user=args.user, model=model.identity,
                              system_prompt='Answer this standalone study question briefly.',
                              namespace='demo-faq', threshold=0.95)

        def ask(text):
            result = agent.ask(text)
            for event in result.trace:
                print('Tool:', json.dumps(event, ensure_ascii=False))
            print('Assistant:', result.answer)

        if args.scripted:
            previous = memory.get('study-style')
            print('Memory from a previous run:', previous['text'] if previous else '(none yet)')
            memory.remember('I prefer short Python examples when studying TCP networking.',
                            memory_id='study-style', metadata={'source': 'explicit user preference'})
            print('Saved memory: study-style')
            ask('What Python examples do I prefer for TCP networking?')
            # A reordered prompt has the same lexical vector in the offline baseline.
            for prompt in ['Explain TCP briefly', 'Briefly explain TCP']:
                result = cache.answer(prompt, model.answer, cacheable=True)
                print(f'FAQ [{"cache hit" if result.hit else "model call"}]: {result.answer}')
            print('Cache counters:', json.dumps(cache.stats))
            with Client(port=port) as second:
                restored = MemoryStore(second, embedder, args.user).get('study-style')
                print('New client session recalled:', restored['text'])
            print('Run again with the same AOF to verify memory survives a server restart.')
            return

        print('Commands: /remember ID TEXT, /forget ID, /recall QUERY, /faq QUESTION, /stats, /quit')
        print('Other messages go through the agent tool loop. FAQ caching is only for standalone study facts.')
        while True:
            try:
                text = input('You> ').strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not text:
                continue
            if text == '/quit':
                break
            try:
                if text.startswith('/remember '):
                    _, memory_id, content = text.split(' ', 2)
                    print('Saved:', memory.remember(content, memory_id=memory_id))
                elif text.startswith('/forget '):
                    print('Deleted:', memory.forget(text.split(' ', 1)[1]))
                elif text.startswith('/recall '):
                    for item in memory.recall(text.split(' ', 1)[1]):
                        print(f'[{item.id}] {item.score:.3f} {item.text}')
                elif text.startswith('/faq '):
                    result = cache.answer(text.split(' ', 1)[1], model.answer, cacheable=True)
                    print(f'[{"cache hit" if result.hit else "model call"}] {result.answer}')
                elif text == '/stats':
                    print(json.dumps(cache.stats, indent=2))
                else:
                    ask(text)
            except (ValueError, RuntimeError, OSError, ServerError, ProtocolError) as error:
                print('Error:', error)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=1234)
    parser.add_argument('--user', default='demo-student')
    parser.add_argument('--start-server', metavar='EXECUTABLE')
    parser.add_argument('--hnsw', action='store_true', help='use HNSW for agent memory recall')
    parser.add_argument('--aof', default='data/demo.aof')
    parser.add_argument('--scripted', action='store_true', help='run the walkthrough and exit')
    parser.add_argument('--ollama', metavar='CHAT_MODEL', help='use a real local tool-capable model')
    parser.add_argument('--embedding-model', default='all-minilm')
    parser.add_argument('--ollama-url', default='http://127.0.0.1:11434')
    args = parser.parse_args()
    # Large persisted collections can take longer to replay than a test server's startup deadline.
    context = (local_server(args.start_server, args.aof, extra_args=['--hnsw'] if args.hnsw else [],
                            startup_timeout=None)
               if args.start_server else nullcontext((args.port, None)))
    with context as (port, _):
        run(args, port)


if __name__ == '__main__':
    main()
