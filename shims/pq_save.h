// Read-only observations from P0478T tsd.mibstd2.persistence.master.
// A file already in /tsd/var says nothing about the most recent selection.
// Track the ASL AM/FM record through writeBuffer and an eMMC flush that
// actually included its namespace. No guest memory or timers are changed.
#ifndef MIBLAB_PQ_SAVE_H
#define MIBLAB_PQ_SAVE_H

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

enum PqSaveSite { PQ_NS, PQ_KEY, PQ_ITEM, PQ_RESULT, PQ_COPY };
enum PqSaveState { PQ_CLEAN, PQ_SELECTED, PQ_WRITTEN, PQ_STORED };
typedef struct {
    unsigned station, write_tick, quiet_tick;
    enum PqSaveState state;
    uint64_t key_addr, result_addr;
    // The two PersMaster callers use different stacks. Track each
    // snapshot until the matching flush returns, even across a retune.
    uint64_t copying[2];
} PqSave;

static inline bool pq_select(PqSave *s, unsigned khz, unsigned tick) {
    unsigned previous = s->station;
    if (!khz || khz == previous)
        return false;
    s->station = khz;
    if (!previous)  // Startup, including restoration, is not a change.
        return false;
    s->state = PQ_SELECTED;
    s->write_tick = tick;
    s->quiet_tick = 0;
    s->key_addr = s->result_addr = 0;
    return true;
}

static inline const char *pq_observe(PqSave *s, enum PqSaveSite site,
                                     uint64_t addr, uint64_t value, unsigned tick) {
    if (site == PQ_RESULT)
        for (unsigned i = 0; i < 2; ++i)
            if (s->copying[i] == addr)
                s->copying[i] = 0;
    switch (site) {
    case PQ_COPY:
        // The locked snapshot saves (key, namespace) at fp-0xf4.
        // After unlock, a newer write may arrive before the old
        // snapshot clears the same dirty bit. The old result at
        // fp-0x8224 says nothing about the newer record.
        if (value == (UINT64_C(5052) << 32) && addr > 0x8130) {
            uint64_t result = addr - 0x8130;
            unsigned slot = s->copying[0] && s->copying[0] != result;
            s->copying[slot] = result;
        }
        break;
    case PQ_NS:
        // dispatch_writeBuffer reads namespace and 64-bit key at +12/+16.
        s->key_addr = value == 5052 ? addr + 4 : 0;
        break;
    case PQ_KEY:
        if (s->key_addr && addr == s->key_addr && value == UINT64_C(0x101000000)) {
            // The active user's AM/FM declaration 1. Rewriting the
            // same declaration during a flush does not necessarily
            // dirty the vault a second time. Restart the quiet interval.
            s->key_addr = 0;
            if (s->state == PQ_CLEAN)
                return NULL;
            s->write_tick = tick;
            s->quiet_tick = 0;
            if (s->copying[0] || s->copying[1]) {
                s->result_addr = 0;
                s->state = PQ_SELECTED;
                return "overlap";
            }
            if (s->state == PQ_SELECTED)
                s->state = PQ_WRITTEN;
            return "write";
        }
        s->key_addr = 0;
        break;
    case PQ_ITEM:
        // eMMC flush loads (key 0, namespace 5052) at [fp-0x8204].
        // Its result at [fp-0x8224] must come from that same stack
        // frame. Calls can overlap as the manager releases its lock.
        if (s->state >= PQ_WRITTEN && addr > 32 && value == (UINT64_C(5052) << 32))
            s->result_addr = addr - 32;
        break;
    case PQ_RESULT:
        // During a rapid band change ASL can write the final declaration
        // *before* J5 sees selectStation. After two flush periods with no
        // new write, allow the host to check the actual QNX6 record.
        if (s->state == PQ_SELECTED && s->quiet_tick && value != 1) {
            s->quiet_tick = 0;
            s->write_tick = tick;
            return "failed";
        }
        if (s->state == PQ_SELECTED && !s->quiet_tick && value == 1 &&
            tick && tick - s->write_tick >= 10000) {
            s->quiet_tick = tick;
            return "quiet";
        }
        if (s->result_addr && addr == s->result_addr) {
            s->result_addr = 0;
            s->state = value == 1 ? PQ_STORED : PQ_WRITTEN;
            if (value != 1)
                return "failed";
            return "flushed";
        }
        // Require a successful follow-up after one quiet 5 s
        // PersFlushTimer interval. A preceding tune can generate a
        // second deferred write about 4 s after the first one.
        if (!s->result_addr && s->state == PQ_STORED && value == 1 &&
            tick - s->write_tick >= 5000) {
            s->state = PQ_CLEAN;
            return "settled";
        }
        break;
    }
    return NULL;
}
// A newer request or write cancels the read-only observation. It can
// never stand in for a failed flush or bypass an in-progress write.
static inline bool pq_confirm(PqSave *s, unsigned verified_tick) {
    if (s->state != PQ_SELECTED || !s->quiet_tick || verified_tick != s->quiet_tick)
        return false;
    s->state = PQ_CLEAN;
    s->quiet_tick = 0;
    return true;
}
#endif
