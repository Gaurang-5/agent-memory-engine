#include "vector_math.h"
#include <cmath>
#include <cstring>
#include <stdexcept>

std::vector<float> decode_vector(const std::string &bytes) {
    if (bytes.empty() || bytes.size() % sizeof(float) || bytes.size() / sizeof(float) > 4096)
        throw std::invalid_argument("vector must contain 1..4096 float32 values");
    std::vector<float> v(bytes.size() / sizeof(float));
    memcpy(v.data(), bytes.data(), bytes.size());
    double squared = 0;
    for (float x : v) {
        if (!std::isfinite(x)) throw std::invalid_argument("vector values must be finite");
        squared += double(x) * x;
    }
    if (squared == 0) throw std::invalid_argument("zero vectors have no cosine similarity");
    double norm = std::sqrt(squared);
    for (float &x : v) x = float(x / norm);
    return v;
}

double cosine_similarity(const std::vector<float> &a, const std::vector<float> &b) {
    if (a.size() != b.size()) throw std::invalid_argument("vector dimension mismatch");
    double dot = 0, na = 0, nb = 0;
    for (size_t i = 0; i < a.size(); ++i) {
        dot += double(a[i]) * b[i];
        na += double(a[i]) * a[i];
        nb += double(b[i]) * b[i];
    }
    // Correct float32 normalization rounding, including exact-match thresholds.
    return std::fmax(-1.0, std::fmin(1.0, dot / std::sqrt(na * nb)));
}
