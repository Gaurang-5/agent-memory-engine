#include "options.h"
#include <sys/socket.h>
#include <unistd.h>
#include <signal.h>
#include <string>
#include <vector>
#include <stdexcept>
#include <cinttypes>

using Bytes = std::vector<uint8_t>;
static constexpr size_t max_message = 32 << 20;

template<class T> static void append(Bytes &out, T value) {
    const auto *p = reinterpret_cast<const uint8_t *>(&value);
    out.insert(out.end(), p, p + sizeof(value));
}

static void transfer(int fd, uint8_t *data, size_t count, bool sending) {
    while (count) {
        ssize_t n = sending ? write(fd, data, count) : read(fd, data, count);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) throw std::runtime_error(n == 0 ? "server closed the connection" : strerror(errno));
        data += n;
        count -= static_cast<size_t>(n);
    }
}

// Decode with bounds checks before every read, including nested array elements.
struct Reader {
    const Bytes &data;
    size_t pos = 0;
    bool command_error = false;

    template<class T> T number() {
        if (data.size() - pos < sizeof(T)) throw std::runtime_error("truncated response");
        T value;
        memcpy(&value, data.data() + pos, sizeof(T));
        pos += sizeof(T);
        return value;
    }
    std::string string() {
        uint32_t length = number<uint32_t>();
        if (length > data.size() - pos) throw std::runtime_error("truncated string");
        std::string result(reinterpret_cast<const char *>(data.data() + pos), length);
        pos += length;
        return result;
    }
    static void print_string(const std::string &s) {
        putchar('"');
        for (unsigned char c : s) {
            if (c == '"' || c == '\\') printf("\\%c", c);
            else if (c == '\n') printf("\\n");
            else if (c == '\r') printf("\\r");
            else if (c == '\t') printf("\\t");
            else if (c < 32 || c >= 127) printf("\\x%02x", c);
            else putchar(c);
        }
        puts("\"");
    }
    void value(unsigned depth = 0) {
        if (depth > 64) throw std::runtime_error("response nesting exceeds limit");
        switch (number<uint8_t>()) {
        case 0: puts("(nil)"); break;
        case 1: {
            auto code = number<uint32_t>();
            auto message = string();
            printf("(error) %u ", code);
            print_string(message);
            command_error = true;
            break;
        }
        case 2: print_string(string()); break;
        case 3: printf("(integer) %" PRId64 "\n", number<int64_t>()); break;
        case 4: printf("(double) %.17g\n", number<double>()); break;
        case 5: {
            uint32_t count = number<uint32_t>();
            if (count > data.size() - pos) throw std::runtime_error("invalid array length");
            if (!count) puts("(empty array)");
            for (uint32_t i = 0; i < count; ++i) {
                printf("%u) ", i + 1);
                value(depth + 1);
            }
            break;
        }
        default: throw std::runtime_error("unknown response tag");
        }
    }
};

int main(int argc, char **argv) {
    Options options;
    if (!parse_options(argc, argv, false, options)) { usage(false); return 2; }
    signal(SIGPIPE, SIG_IGN);
    int fd = -1;
    try {
        Bytes request;
        append<uint32_t>(request, 0);
        append<uint32_t>(request, static_cast<uint32_t>(argc - options.first_command));
        for (int i = options.first_command; i < argc; ++i) {
            size_t length = strlen(argv[i]);
            if (length > max_message || request.size() + 4 + length > max_message + 4)
                throw std::runtime_error("request exceeds 32 MiB");
            append<uint32_t>(request, static_cast<uint32_t>(length));
            request.insert(request.end(), argv[i], argv[i] + length);
        }
        uint32_t length = static_cast<uint32_t>(request.size() - 4);
        memcpy(request.data(), &length, 4);
        fd = socket(AF_INET, SOCK_STREAM, 0);
        if (fd < 0) throw std::runtime_error(strerror(errno));
        timeval timeout{5, 0};
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_port = htons(options.port);
        inet_pton(AF_INET, options.host, &addr.sin_addr);
        if (connect(fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)))
            throw std::runtime_error(std::string("connect: ") + strerror(errno));
        const char *token = getenv(options.auth_env);
        if (options.require_auth && (!token || !*token))
            throw std::runtime_error("required authentication environment variable is missing");
        if (token && *token) {
            size_t token_length = strlen(token);
            if (token_length > max_message - 16) throw std::runtime_error("token exceeds limit");
            Bytes authentication;
            append<uint32_t>(authentication, uint32_t(16 + token_length));
            append<uint32_t>(authentication, 2);
            append<uint32_t>(authentication, 4);
            authentication.insert(authentication.end(), {'a', 'u', 't', 'h'});
            append<uint32_t>(authentication, uint32_t(token_length));
            authentication.insert(authentication.end(), token, token + token_length);
            transfer(fd, authentication.data(), authentication.size(), true);
            uint32_t response_length = 0;
            transfer(fd, reinterpret_cast<uint8_t *>(&response_length), 4, false);
            if (response_length != 7) throw std::runtime_error("authentication failed");
            Bytes reply(response_length);
            transfer(fd, reply.data(), reply.size(), false);
            const Bytes expected{2, 2, 0, 0, 0, 'O', 'K'};
            if (reply != expected) throw std::runtime_error("authentication failed");
        }
        transfer(fd, request.data(), request.size(), true);
        transfer(fd, reinterpret_cast<uint8_t *>(&length), 4, false);
        if (length == 0 || length > max_message) throw std::runtime_error("invalid response length");
        Bytes response(length);
        transfer(fd, response.data(), response.size(), false);
        Reader reader{response};
        reader.value();
        if (reader.pos != response.size()) throw std::runtime_error("trailing response data");
        close(fd);
        return reader.command_error ? 1 : 0;
    } catch (const std::exception &e) {
        if (fd >= 0) close(fd);
        fprintf(stderr, "client: %s\n", e.what());
        return 1;
    }
}
