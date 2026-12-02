// Adapted from James Smith, Build Your Own Redis. See THIRD_PARTY.md.
#pragma once

#include <stddef.h>
#include <pthread.h>
#include <vector>
#include <deque>


struct Work {
    void (*f)(void *) = NULL;
    void *arg = NULL;
};

struct TheadPool {
    std::vector<pthread_t> threads;
    std::deque<Work> queue;
    pthread_mutex_t mu;
    pthread_cond_t not_empty;
    bool stopping = false;
};

void thread_pool_init(TheadPool *tp, size_t num_threads);
void thread_pool_queue(TheadPool *tp, void (*f)(void *), void *arg);
// Drain queued work and join every worker before releasing synchronization state.
void thread_pool_destroy(TheadPool *tp);
