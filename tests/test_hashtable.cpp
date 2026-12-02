#include "hashtable.h"
#include "common.h"
#include <cassert>
#include <random>
#include <unordered_map>

struct Item { HNode node; uint64_t key; };
static bool equal(HNode *a, HNode *b) {
    return container_of(a, Item, node)->key == container_of(b, Item, node)->key;
}
static bool count_node(HNode *, void *arg) { ++*static_cast<size_t *>(arg); return true; }
int main() {
    HMap map;
    std::unordered_map<uint64_t, Item *> reference;
    std::mt19937 random(42);
    // Deliberate collisions plus random operations across successive resizes.
    for (int i = 0; i < 100000; ++i) {
        uint64_t key = random() % 10000;
        Item probe{{nullptr, key % 128}, key};
        if (random() % 3 == 0) {
            HNode *found = hm_delete(&map, &probe.node, equal);
            assert(bool(found) == bool(reference.count(key)));
            if (found) { delete reference.at(key); reference.erase(key); }
        } else if (!reference.count(key)) {
            auto *item = new Item(probe);
            hm_insert(&map, &item->node);
            reference[key] = item;
        }
        HNode *found = hm_lookup(&map, &probe.node, equal);
        assert(found == (reference.count(key) ? &reference.at(key)->node : nullptr));
        assert(hm_size(&map) == reference.size());
    }
    size_t count = 0;
    hm_foreach(&map, count_node, &count);
    assert(count == reference.size());
    for (auto &pair : reference) {
        assert(hm_delete(&map, &pair.second->node, equal) == &pair.second->node);
        delete pair.second;
    }
    assert(hm_size(&map) == 0);
    hm_clear(&map);
}
