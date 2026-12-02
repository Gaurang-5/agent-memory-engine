// Adapted from James Smith, Build Your Own Redis. See THIRD_PARTY.md.
#include <assert.h>
#include "thread_pool.h"


static void *worker(void *arg) {
    TheadPool *tp = (TheadPool *)arg;
    while (true) {
        pthread_mutex_lock(&tp->mu);
        // wait for the condition: a non-empty queue
        while (tp->queue.empty() && !tp->stopping) {
            pthread_cond_wait(&tp->not_empty, &tp->mu);
        }
        if (tp->queue.empty() && tp->stopping) {
            pthread_mutex_unlock(&tp->mu);
            break;
        }

        // got the job
        Work w = tp->queue.front();
        tp->queue.pop_front();
        pthread_mutex_unlock(&tp->mu);

        // do the work
        w.f(w.arg);
    }
    return NULL;
}

void thread_pool_init(TheadPool *tp, size_t num_threads) {
    assert(num_threads > 0);
    tp->stopping = false;

    int rv = pthread_mutex_init(&tp->mu, NULL);
    assert(rv == 0);
    rv = pthread_cond_init(&tp->not_empty, NULL);
    assert(rv == 0);

    tp->threads.resize(num_threads);
    for (size_t i = 0; i < num_threads; ++i) {
        int rv = pthread_create(&tp->threads[i], NULL, &worker, tp);
        assert(rv == 0);
    }
}

void thread_pool_queue(TheadPool *tp, void (*f)(void *), void *arg) {
    pthread_mutex_lock(&tp->mu);
    assert(!tp->stopping);
    tp->queue.push_back(Work {f, arg});
    pthread_cond_signal(&tp->not_empty);
    pthread_mutex_unlock(&tp->mu);
}

void thread_pool_destroy(TheadPool *tp) {
    pthread_mutex_lock(&tp->mu);
    tp->stopping = true;
    pthread_cond_broadcast(&tp->not_empty);
    pthread_mutex_unlock(&tp->mu);
    for (pthread_t thread : tp->threads) pthread_join(thread, nullptr);
    tp->threads.clear();
    pthread_cond_destroy(&tp->not_empty);
    pthread_mutex_destroy(&tp->mu);
}
