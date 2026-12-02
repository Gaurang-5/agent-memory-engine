#include "aof.h"
#include <cerrno>
#include <cstring>
#include <stdexcept>
#include <fcntl.h>
#include <unistd.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <cstdio>

namespace {
constexpr uint32_t max_record = (32 << 20) + 8;
constexpr char magic[] = "MEMLOG01";
[[noreturn]] void fail(const std::string &what) { throw std::runtime_error("AOF: " + what); }
void write_all(int fd, const void *data, size_t size) {
    auto p = static_cast<const char *>(data);
    while (size) {
        ssize_t n = write(fd, p, size);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) fail(std::string("write: ") + strerror(errno));
        p += n; size -= size_t(n);
    }
}
size_t read_up_to(int fd, void *data, size_t size) {
    auto p = static_cast<char *>(data);
    size_t total = 0;
    while (total < size) {
        ssize_t n = read(fd, p + total, size - total);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) fail(std::string("read: ") + strerror(errno));
        if (!n) break;
        total += size_t(n);
    }
    return total;
}
uint32_t crc32(const std::vector<uint8_t> &bytes) {
    uint32_t crc = ~uint32_t(0);
    for (uint8_t byte : bytes) {
        crc ^= byte;
        for (int i = 0; i < 8; ++i) crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U)));
    }
    return ~crc;
}
template<class T> void put(std::vector<uint8_t> &data, T value) {
    const auto *p = reinterpret_cast<const uint8_t *>(&value);
    data.insert(data.end(), p, p + sizeof(T));
}
template<class T> T take(const std::vector<uint8_t> &data, size_t &pos) {
    if (data.size() - pos < sizeof(T)) fail("invalid record");
    T value;
    memcpy(&value, data.data() + pos, sizeof(T));
    pos += sizeof(T);
    return value;
}
void sync_file(int fd) { if (fsync(fd)) fail(std::string("fsync: ") + strerror(errno)); }
}

AppendOnlyLog::~AppendOnlyLog() { if (fd_ >= 0) close(fd_); }

void AppendOnlyLog::open(const std::string &path,
        const std::function<void(uint64_t, std::vector<std::string> &)> &replay) {
    fd_ = ::open(path.c_str(), O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    if (fd_ < 0) fail(std::string("open: ") + strerror(errno));
    if (flock(fd_, LOCK_EX | LOCK_NB)) fail("file is locked by another server");
    struct stat st{};
    if (fstat(fd_, &st) || !S_ISREG(st.st_mode)) fail("expected a regular file");
    if (!st.st_size) {
        write_all(fd_, magic, 8);
        sync_file(fd_);
        // Persist the directory entry as well as the new file's contents.
        size_t slash = path.rfind('/');
        std::string dir = slash == std::string::npos ? "." : (slash == 0 ? "/" : path.substr(0, slash));
        int parent = ::open(dir.c_str(), O_RDONLY | O_CLOEXEC);
        if (parent < 0) fail("cannot open parent directory");
        int rv = fsync(parent); int error = errno; close(parent);
        if (rv) fail(std::string("directory fsync: ") + strerror(error));
    } else {
        char header[8];
        if (read_up_to(fd_, header, 8) != 8 || memcmp(header, magic, 8)) fail("invalid file header");
        off_t good = 8;
        while (true) {
            uint32_t frame[2];
            size_t n = read_up_to(fd_, frame, sizeof(frame));
            if (!n) break;
            bool incomplete = n != sizeof(frame);
            if (!incomplete && (frame[0] < 12 || frame[0] > max_record)) fail("invalid record size");
            std::vector<uint8_t> data(incomplete ? 0 : frame[0]);
            if (!incomplete) incomplete = read_up_to(fd_, data.data(), data.size()) != data.size();
            if (incomplete) {
                if (ftruncate(fd_, good)) fail("cannot truncate incomplete tail");
                sync_file(fd_);
                fprintf(stderr, "AOF: discarded incomplete final record at byte %lld\n", (long long)good);
                break;
            }
            if (crc32(data) != frame[1]) fail("checksum mismatch; refusing to replay corrupt data");
            size_t pos = 0;
            uint64_t timestamp = take<uint64_t>(data, pos);
            uint32_t count = take<uint32_t>(data, pos);
            if (!count || count > 200000) fail("invalid argument count");
            std::vector<std::string> command;
            for (uint32_t i = 0; i < count; ++i) {
                uint32_t len = take<uint32_t>(data, pos);
                if (len > data.size() - pos) fail("invalid argument length");
                command.emplace_back(reinterpret_cast<const char *>(data.data() + pos), len);
                pos += len;
            }
            if (pos != data.size()) fail("trailing record data");
            replay(timestamp, command);
            good += off_t(sizeof(frame) + data.size());
        }
    }
    if (lseek(fd_, 0, SEEK_END) < 0) fail("seek failed");
}

void AppendOnlyLog::append(uint64_t timestamp, const std::vector<std::string> &command) {
    if (!enabled()) return;
    std::vector<uint8_t> data;
    put(data, timestamp);
    put(data, uint32_t(command.size()));
    for (const auto &arg : command) {
        put(data, uint32_t(arg.size()));
        data.insert(data.end(), arg.begin(), arg.end());
    }
    if (data.size() > max_record) fail("record too large");
    uint32_t frame[] = {uint32_t(data.size()), crc32(data)};
    write_all(fd_, frame, sizeof(frame));
    write_all(fd_, data.data(), data.size());
    sync_file(fd_);
}
