// The DM814x interrupt line and the A8 run on separate host threads.
// SIR_IRQ is an emulated INTCPS register in shared QEMU board RAM.
// Keep the claim until QNX writes NEWIRQAGR, including through MIR_SET.
#ifndef MIBLAB_PQ_INTC_H
#define MIBLAB_PQ_INTC_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    unsigned claims, spurious, late, masked, nested, retired;
    unsigned entries, delivered, refused;
} PqIntc;

static inline unsigned pq_sir_load(const uint32_t *sir) {
    return __atomic_load_n(sir, __ATOMIC_ACQUIRE);
}

// Only invalidate the vector we actually observed. This is needed when
// the qtest line-down command has not yet run on the I/O thread. Without
// retirement, a nested IRQ can claim the *same* masked source on return
// from NEWIRQAGR and eventually overflow the QNX kernel stack.
static inline bool pq_sir_retire(uint32_t *sir, unsigned vector) {
    uint32_t expected = vector;
    return __atomic_compare_exchange_n(sir, &expected, UINT32_MAX, false,
                                       __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
}

// The host posts one level. Resolve it on the A8 thread at IRQ entry,
// not on the qtest thread when it first sampled the interrupt mask.
// A source can be masked while external IRQ is asserted. In that case
// return the spurious value without acknowledging the device.
static inline unsigned pq_intc_vector(PqIntc *c, unsigned offer, unsigned mask,
                                      unsigned active) {
    ++c->entries;
    unsigned v = offer - 1u;  // zero denotes a withdrawn or consumed offer
    if (v >= 96)
        return UINT32_MAX;
    if (active || (mask & (1u << (v & 31)))) {
        ++c->refused;
        return UINT32_MAX;
    }
    ++c->delivered;
    return v;
}

static inline void pq_intc_claim(PqIntc *c, unsigned vector, unsigned mask,
                                 unsigned active) {
    c->claims++;
    if (mask & (1u << (vector & 31)))
        c->masked++;
    if (active)
        c->nested++;
}
#endif
