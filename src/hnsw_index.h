#pragma once

#include <cstddef>
#include <memory>
#include <string>
#include <vector>

// Single-thread-owned, derived index for one namespace of normalized vectors.
class HnswIndex {
public:
    explicit HnswIndex(std::size_t dimensions);
    ~HnswIndex();
    void upsert(const std::string &key, const std::vector<float> &normalized);
    void erase(const std::string &key);
    std::vector<std::string> search(const std::vector<float> &normalized,
                                    std::size_t k, std::size_t ef) const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};
