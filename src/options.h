#pragma once
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cstdint>
#include <arpa/inet.h>

struct Options {
    const char *host = "127.0.0.1";
    uint16_t port = 1234;
    uint64_t idle_ms = 60000;
    const char *aof = nullptr;
    const char *auth_env = "MEMORY_ENGINE_TOKEN";
    bool require_auth = false;
    bool hnsw = false;
    size_t max_clients = 128;
    int first_command = 1;
};

inline bool parse_uint(const char *s, unsigned long long max, unsigned long long &value) {
    if (!*s) return false;
    for (const char *p = s; *p; ++p) if (*p < '0' || *p > '9') return false;
    errno = 0;
    char *end = nullptr;
    value = strtoull(s, &end, 10);
    return errno != ERANGE && !*end && value <= max;
}

inline void usage(bool server) {
    if (server) {
        puts("Usage: server [--host IPv4] [--port PORT] [--idle-ms MS] [--aof PATH] [--auth-env NAME] [--max-clients N] [--hnsw]\n"
             "Defaults: 127.0.0.1:1234, 60000 ms idle timeout. Port 0 selects a free port.");
    } else {
        puts("Usage: client [--host IPv4] [--port PORT] [--auth-env NAME] COMMAND [ARG ...]\n"
             "Example: client set greeting 'hello world'\n"
             "Commands: ping, get, set, del, keys, zadd, zrem, zscore, zquery, pexpire, pttl");
    }
}

inline bool parse_options(int argc, char **argv, bool server, Options &out) {
    int i = 1;
    for (; i < argc; ++i) {
        const char *arg = argv[i];
        if (!strcmp(arg, "--help") || !strcmp(arg, "-h")) {
            usage(server);
            std::exit(0);
        }
        if (!strcmp(arg, "--")) { ++i; break; }
        if (arg[0] != '-') break;
        if (server && !strcmp(arg, "--hnsw")) { out.hnsw = true; continue; }
        if (i + 1 == argc) return false;
        const char *value = argv[++i];
        unsigned long long n = 0;
        if (!strcmp(arg, "--host")) {
            in_addr addr{};
            if (inet_pton(AF_INET, value, &addr) != 1) return false;
            out.host = value;
        } else if (!strcmp(arg, "--port") || !strcmp(arg, "-p")) {
            if (!parse_uint(value, 65535, n) || (!server && n == 0)) return false;
            out.port = static_cast<uint16_t>(n);
        } else if (!strcmp(arg, "--auth-env")) {
            if (!*value) return false;
            out.auth_env = value;
            out.require_auth = true;
        } else if (server && !strcmp(arg, "--max-clients")) {
            if (!parse_uint(value, 65536, n) || n == 0) return false;
            out.max_clients = size_t(n);
        } else if (server && !strcmp(arg, "--aof")) {
            if (!*value) return false;
            out.aof = value;
        } else if (server && !strcmp(arg, "--idle-ms")) {
            if (!parse_uint(value, 86400000, n) || n == 0) return false;
            out.idle_ms = n;
        } else return false;
    }
    out.first_command = i;
    return server ? i == argc : i < argc;
}
