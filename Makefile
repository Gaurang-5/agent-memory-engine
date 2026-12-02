.PHONY: all build test sanitize run clean
all: build
build:
	cmake -S . -B build -DCMAKE_BUILD_TYPE=RelWithDebInfo
	cmake --build build --parallel
test: build
	ctest --test-dir build --output-on-failure
sanitize:
	cmake -S . -B build-sanitize -DCMAKE_BUILD_TYPE=Debug -DENABLE_SANITIZERS=ON
	cmake --build build-sanitize --parallel
	ctest --test-dir build-sanitize --output-on-failure
run: build
	./build/server
clean:
	rm -rf build build-sanitize

.PHONY: demo agent evaluate
demo: build
	PYTHONPATH=python python3 examples/agent_demo.py --start-server ./build/server --scripted
agent: build
	PYTHONPATH=python python3 examples/agent_demo.py --start-server ./build/server
evaluate: build
	PYTHONPATH=python python3 benchmarks/evaluate.py --server ./build/server

CHAT_MODEL ?= qwen3.5:2b
EMBEDDING_MODEL ?= all-minilm
.PHONY: agent-ai demo-ai evaluate-ai
agent-ai: build
	PYTHONPATH=python python3 examples/agent_demo.py --start-server ./build/server --aof data/ai.aof --ollama $(CHAT_MODEL) --embedding-model $(EMBEDDING_MODEL)
demo-ai: build
	PYTHONPATH=python python3 examples/agent_demo.py --start-server ./build/server --aof data/ai.aof --scripted --ollama $(CHAT_MODEL) --embedding-model $(EMBEDDING_MODEL)
evaluate-ai: build
	PYTHONPATH=python python3 benchmarks/evaluate.py --server ./build/server --embedding-model $(EMBEDDING_MODEL) --output benchmarks/results-all-minilm.json

PYTHON ?= python3
.PHONY: benchmark-hnsw chart-hnsw
benchmark-hnsw: build
	PYTHONPATH=python $(PYTHON) benchmarks/hnsw_benchmark.py --server ./build/server
chart-hnsw:
	$(PYTHON) benchmarks/plot_hnsw.py

.PHONY: benchmark-mixed chart-mixed
benchmark-mixed: build
	PYTHONPATH=python $(PYTHON) benchmarks/mixed_load.py --server ./build/server
chart-mixed:
	$(PYTHON) benchmarks/plot_mixed.py
