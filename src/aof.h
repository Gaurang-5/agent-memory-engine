#pragma once
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

class AppendOnlyLog {
    int fd_ = -1;
public:
    ~AppendOnlyLog();
    bool enabled() const { return fd_ >= 0; }
    // Lock exclusively, verify/replay records, and truncate only an incomplete tail.
    void open(const std::string &path,
              const std::function<void(uint64_t, std::vector<std::string> &)> &replay);
    // Sync before acknowledging the command. Failure is fatal to the server.
    void append(uint64_t wall_ms, const std::vector<std::string> &command);
};
