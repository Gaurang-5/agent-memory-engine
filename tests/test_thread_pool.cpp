#include "thread_pool.h"
#include <atomic>
#include <cassert>
#include <thread>

static void increment(void *arg) { ++*static_cast<std::atomic<int> *>(arg); }
int main() {
    TheadPool pool;
    std::atomic<int> completed{0};
    thread_pool_init(&pool, 4);
    std::thread producers[4];
    for (auto &producer : producers) producer = std::thread([&] {
        for (int i = 0; i < 10000; ++i) thread_pool_queue(&pool, increment, &completed);
    });
    for (auto &producer : producers) producer.join();
    thread_pool_destroy(&pool);
    assert(completed == 40000);
    thread_pool_init(&pool, 2);
    thread_pool_destroy(&pool);  // Empty queues shut down too.
}
