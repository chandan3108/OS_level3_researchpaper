#import <Foundation/Foundation.h>
#include <pthread/qos.h>
#include <stdint.h>
#include <stdlib.h>

int set_service_class(int high) {
    return pthread_set_qos_class_self_np(high ? QOS_CLASS_USER_INITIATED : QOS_CLASS_BACKGROUND, 0);
}

int read_thermal_state(void) {
    return (int)[NSProcessInfo processInfo].thermalState;
}

uint64_t integer_work(uint64_t state, uint32_t units) {
    for (uint32_t i = 0; i < units; ++i) {
        state ^= state >> 13;
        state *= UINT64_C(0xd1342543de82ef95);
        state ^= state << 17;
    }
    return state;
}

uint32_t *new_chain(uint32_t size, uint64_t seed) {
    uint32_t *chain = malloc((size_t)size * sizeof(*chain));
    uint32_t *order = malloc((size_t)size * sizeof(*order));
    if (!chain || !order) {
        free(chain);
        free(order);
        return NULL;
    }
    for (uint32_t i = 0; i < size; ++i) order[i] = i;
    for (uint32_t i = size - 1; i > 0; --i) {
        seed = integer_work(seed, 1);
        uint32_t j = seed % (i + 1);
        uint32_t saved = order[j];
        order[j] = order[i];
        order[i] = saved;
    }
    for (uint32_t i = 1; i < size; ++i) chain[order[i - 1]] = order[i];
    chain[order[size - 1]] = order[0];
    free(order);
    return chain;
}

uint32_t memory_work(const uint32_t *chain, uint32_t state, uint32_t units) {
    for (uint32_t i = 0; i < units; ++i) state = chain[state];
    return state;
}

void free_chain(uint32_t *chain) {
    free(chain);
}
