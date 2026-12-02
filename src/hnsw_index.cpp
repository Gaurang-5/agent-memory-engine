#include "hnsw_index.h"

// Use upstream's portable distance implementation on every architecture.
// This also avoids the x86 speculative lookahead loads at adjacency-list ends.
#define NO_MANUAL_VECTORIZATION
#include <hnswlib/hnswlib.h>
#include <algorithm>
#include <limits>
#include <stdexcept>
#include <unordered_map>

using Label = hnswlib::labeltype;
constexpr std::size_t kInitialCapacity = 8;
constexpr std::size_t kMaxLinks = 16;
constexpr std::size_t kConstructionEf = 100;
constexpr std::size_t kGraphSeed = 100;

struct HnswIndex::Impl {
    explicit Impl(std::size_t dimensions)
        : dimensions(dimensions), space(dimensions),
          graph(&space, kInitialCapacity, kMaxLinks, kConstructionEf, kGraphSeed, true) {}

    void check_dimensions(const std::vector<float> &vector) const {
        if (vector.size() != dimensions) throw std::invalid_argument("HNSW dimension mismatch");
    }

    std::size_t dimensions;
    hnswlib::InnerProductSpace space;
    hnswlib::HierarchicalNSW<float> graph;
    std::unordered_map<std::string, Label> labels;
    std::unordered_map<Label, std::string> keys;
    Label next_label = 0;
};

HnswIndex::HnswIndex(std::size_t dimensions) {
    if (!dimensions || dimensions > 4096) throw std::invalid_argument("HNSW invalid dimension");
    impl_ = std::make_unique<Impl>(dimensions);
}

HnswIndex::~HnswIndex() = default;

void HnswIndex::upsert(const std::string &key, const std::vector<float> &normalized) {
    auto &index = *impl_;
    index.check_dimensions(normalized);
    auto existing = index.labels.find(key);
    if (existing != index.labels.end()) {
        // A live update must keep its label even if other vertices were deleted.
        index.graph.addPoint(normalized.data(), existing->second, false);
        return;
    }

    auto capacity = index.graph.getMaxElements();
    if (index.labels.size() == capacity) {
        // hnswlib uses a signed int for the visited-list capacity internally.
        constexpr std::size_t limit = std::numeric_limits<int>::max();
        if (capacity >= limit) throw std::length_error("HNSW capacity exceeded");
        index.graph.resizeIndex(std::min(limit, capacity * 2));
    }
    if (index.next_label == std::numeric_limits<Label>::max())
        throw std::length_error("HNSW label space exhausted");
    const auto label = index.next_label++;
    index.graph.addPoint(normalized.data(), label, true);  // reuse a tombstone if available
    index.labels.emplace(key, label);
    index.keys.emplace(label, key);
}

void HnswIndex::erase(const std::string &key) {
    auto &index = *impl_;
    auto entry = index.labels.find(key);
    if (entry == index.labels.end()) return;
    index.graph.markDelete(entry->second);
    index.keys.erase(entry->second);
    index.labels.erase(entry);
}

std::vector<std::string> HnswIndex::search(const std::vector<float> &normalized,
                                           std::size_t k, std::size_t ef) const {
    auto &index = *impl_;
    index.check_dimensions(normalized);
    k = std::min(k, index.labels.size());
    if (!k) return {};
    index.graph.setEf(std::max(k, ef));
    auto candidates = index.graph.searchKnn(normalized.data(), k);
    std::vector<std::string> keys;
    keys.reserve(candidates.size());
    while (!candidates.empty()) {
        keys.push_back(index.keys.at(candidates.top().second));
        candidates.pop();
    }
    std::reverse(keys.begin(), keys.end());
    return keys;
}
