#pragma once
#include <string>
#include <vector>

// Float32 little-endian wire vectors, normalized once on insertion/query.
std::vector<float> decode_vector(const std::string &bytes);
double cosine_similarity(const std::vector<float> &a, const std::vector<float> &b);
