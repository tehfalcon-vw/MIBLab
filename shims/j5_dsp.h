// Offline C674x interpreter for the stock J5 boot stream. TI SPRUFE8B.
// Keep the decoded machine state at unsupported instructions for inspection.
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stdbool.h>

typedef struct {
    uint32_t task, sp, resume, loop, condition, repeated, polling, mask, deferred, remaining;
} DspPoll;

typedef struct {
    unsigned owner, completed, misses;
    uint64_t start, longest;
} DspWait;

typedef struct {
    DspPoll suspended[32];
    unsigned suspended_count, poll_saves, poll_resumes;
    uint32_t r[2][32], cr[32], pc, target, delay, pending_target[6], pending_delay[6], queued;
    uint64_t cycles; // Keep pending writes distinct from the empty slot across TSCL wrap.
    unsigned last_addr, condition, repeated, polling, phase, timer[24], timer_level, mar[256],
        cache[3], mux[3], flags[4], masks[4], mail_level, sgie, loop, deferred, remaining, mask,
        interrupts, received, sent, audio_irqs, audio_clears;
    unsigned long long issued, compact;
    struct {
        uint64_t when;
        unsigned bank, reg, value;
    } loads[24];           // Two parallel doubleword loads per cycle plus arithmetic results
    uint32_t active_loads; // Bit i is set exactly while loads[i].when is nonzero.
    uint32_t pad[3], mmu[24], tlb[32], tlb_valid, cache_base, task, switches, reserved;
    bool allow_reserved, audio, audio_discard, audio_poll, edma_enabled, audio_buffer_seen;
    uint64_t audio_frames, loop8_runs, ccnt_channels;
    unsigned ccnt_timeouts;
    unsigned audio_port[16];
    uint64_t audio_enable, audio_ier, audio_ipr;
    uint8_t *ddr;
    const char *stop;
    DspWait waits[3];
    unsigned ccnt_before_setup;
    bool ch36_programmed;
    uint64_t ch36_frames, loop2_runs, tsc_start;
    unsigned busy_ticks;
    uint64_t audio_dummy;
    void (*advance_audio)(uint64_t);
    unsigned amp_start, amp_end;
    uint64_t mcasp_ready[6][2]; // GBLCTL RX and TX clocks latch independently.
    unsigned mcasp_latches;
} Dsp;
static Dsp dsp;
enum { DSP_SAMPLE_CYCLES = 12500 }; // 600 MHz / 48 kHz
typedef bool (*DspIo)(unsigned, bool, uint32_t *);
static DspIo dsp_io;
static uint8_t *dsp_local;
static uint8_t *dsp_pointer(Dsp *d, uint32_t addr, unsigned n) {
    if (addr >= 0x80000000 && addr <= 0x88000000 - n)
        return d->ddr + (addr - 0x80000000);
    if (dsp_local && ((addr >= 0x10800000 && addr <= 0x10840000 - n) ||
                      (addr >= 0x10f00000 && addr <= 0x10f08000 - n)))
        return dsp_local + (addr - 0x10800000);
    return NULL;
}

// TI SPRUGZ8G mailbox user 1 -> event 56 (default SoC routing).
// CPU INT4..15 selection belongs to the guest, never force a vector.
static void dsp_event(Dsp *d, unsigned event) {
    unsigned bank = event / 32, bit = 1u << (event % 32);
    d->flags[bank] |= bit;
    for (unsigned i = 0; i < 12; i++) {
        unsigned sel = (d->mux[i / 4] >> (8 * (i % 4))) & 127;
        if (sel == event || (sel == bank && !(d->masks[bank] & bit)))
            d->cr[2] |= 1u << (4 + i);
    }
}
static inline void dsp_mail_level(Dsp *d, bool high) {
    if (high && !d->mail_level)
        dsp_event(d, 56);
    d->mail_level = high;
}
// Timer3 at the DSP L4 alias. Advance in input clock ticks.
static void timer_signal(Dsp *d) {
    unsigned level = d->timer[10] & d->timer[11] & 2;
    if (level && !d->timer_level)
        dsp_event(d, 51);
    d->timer_level = level;
}
static inline void dsp_timer_advance(Dsp *d, unsigned ticks) {
    unsigned *t = d->timer;
    if (!(t[14] & 1))
        return;
    uint64_t total = (uint64_t)t[15] + ticks;
    if (total >> 32) {
        t[10] |= 2;
        if (t[14] & 2)
            total = t[16] + (total - (1ull << 32)) % ((1ull << 32) - t[16]);
        else
            t[14] &= ~1u;
        timer_signal(d);
    }
    t[15] = (uint32_t)total;
}
static bool timer_io(Dsp *d, unsigned off, bool write, uint32_t *val) {
    unsigned *t = d->timer;
    if (!write) {
        *val = off == 0x24 ? t[10] : off == 0x28 ? t[10] & t[11] : off == 0x30 ? t[11] : t[off / 4];
        return true;
    }
    switch (off) {
    case 0x10:
        if (*val & 1)
            memset(t, 0, sizeof d->timer);
        t[4] = *val & ~1u;
        break;
    case 0x24:
        t[10] |= *val;
        break;
    case 0x28:
        t[10] &= ~*val;
        break;
    case 0x2c:
        t[11] |= *val;
        break;
    case 0x30:
        t[11] &= ~*val;
        break;
    case 0x44:
        t[15] = t[16];
        break;
    case 0x48:
        break; // posted writes complete immediately
    default:
        t[off / 4] = *val;
    }
    timer_signal(d);
    return true;
}
static bool dsp_intc(Dsp *d, unsigned off, bool write, uint32_t *v) {
    unsigned group = off / 4 % 4;
    if (off >= 0x104 && off <= 0x10c) {
        unsigned idx = (off - 0x104) / 4;
        if (write)
            d->mux[idx] = *v & 0x7f7f7f7f;
        else
            *v = d->mux[idx];
        return true;
    }
    switch (off & ~15u) {
    case 0:
        if (!write)
            *v = d->flags[group];
        break;
    case 0x20:
        if (write)
            d->flags[group] |= *v;
        else
            *v = 0;
        break;
    case 0x40:
        if (write)
            d->flags[group] &= ~*v;
        else
            *v = 0;
        break;
    case 0x80:
        if (write)
            d->masks[group] = *v;
        else
            *v = d->masks[group];
        break;
    case 0xa0:
        if (!write)
            *v = d->flags[group] & ~d->masks[group];
        break;
    default:
        return false;
    }
    return true;
}
static bool dsp_mem(Dsp *d, uint32_t addr, unsigned n, bool write, uint32_t *v) {
    d->last_addr = addr;
    if ((n != 1 && n != 2 && n != 4) || (addr & (n - 1)))
        return false;
    // P0478T stores a zero byte before binding this object at 0x811d7910.
    // As with the scheduler startup accesses, never map the null page.
    if (d->audio && !d->audio_discard && d->pc == 0x81185048 && d->allow_reserved && d->task &&
        addr == 24 && n == 1 && write && (uint8_t)*v == 0) {
        d->audio_discard = true;
        fprintf(stderr, "C674x audio reserved bus byte discard at 24\n");
        return true;
    }
    // The P0478T MainThread initializer calls the priority routine before
    // the scheduler has a current task. Model only the observed reserved
    // bus transactions. Nothing is stored at zero. Strict mode traps them.
    if (addr < 0x1000 && !d->task && d->allow_reserved && n == 4 && !(d->cr[4] & 0xfff0)) {
        unsigned access = d->reserved;
        static const unsigned offsets[] = {8, 40, 8, 20, 64, 8, 12};
        if (access >= 7 || offsets[access] != addr || write != (access >= 4))
            return false;
        fprintf(stderr, "C674x reserved bus %s pc=%08x addr=%08x\n",
                write ? "discard" : "read zero", d->pc, addr);
        d->reserved++;
        if (!write)
            *v = 0;
        return true;
    }
    if (d->audio && n == 4 &&
        ((addr >= 0x47000110 && addr <= 0x4700012c) || addr == 0x47000148 || addr == 0x4c000000)) {
        unsigned *reg = &d->audio_port[addr == 0x4c000000 ? 15 : (addr - 0x47000110) / 4];
        if (write)
            *reg = *v;
        else
            *v = *reg;
        return true;
    }
    // Control-module pad configuration, no external pins attached.
    if (n == 4 && (addr == 0x08140ac8 || addr == 0x08140acc || addr == 0x081408e0)) {
        unsigned idx = addr == 0x081408e0 ? 2 : (addr - 0x08140ac8) / 4;
        if (write)
            d->pad[idx] = *v;
        else
            *v = d->pad[idx];
        return true;
    }
    // Coherent RAM makes L2 writeback/invalidate and L1P invalidation synchronous.
    if (n == 4 &&
        (addr == 0x01844000 || addr == 0x01844018 || addr == 0x0184401c || addr == 0x01845028 ||
         addr == 0x01844004 || addr == 0x01844010 || addr == 0x01844014)) {
        if (addr == 0x01844010 && write)
            d->cache_base = *v;
        if (!write)
            *v = addr == 0x01844010 ? d->cache_base : 0;
        return true;
    }
    if (n == 4 && addr >= 0x08010000 && addr < 0x08010060) {
        // SPRUGZ8G 1.5.5. Only identity TLB entries are supported.
        unsigned off = addr - 0x08010000;
        unsigned *mm = d->mmu;
        if (!write) {
            *v = mm[off / 4];
            if (off == 0x14)
                mm[5] = 1; // reset busy through the first status read
            return true;
        }
        if (off == 0x10 && (*v & 2)) {
            memset(mm, 0, sizeof d->mmu);
            d->tlb_valid = 0;
            return true;
        }
        if (off == 0x54 && (*v & 1)) {
            unsigned slot = (mm[0x50 / 4] >> 4) & 31;
            unsigned cam = mm[0x58 / 4];
            if ((cam & 0xfffff000) != (mm[0x5c / 4] & 0xfffff000))
                return false;
            d->tlb[slot] = cam;
            if (cam & 4)
                d->tlb_valid |= 1u << slot;
            else
                d->tlb_valid &= ~(1u << slot);
            return true;
        }
        if (off != 0x10 && off != 0x1c && off != 0x44 && off != 0x50 && off != 0x58 && off != 0x5c)
            return false;
        mm[off / 4] = *v;
        return true;
    }
    uint8_t *ptr = dsp_pointer(d, addr, n);
    if (ptr) {
        // Report only guest stores. The DSP owns the complete sequence.
        if (write && n == 1 && addr == 0x87f20000 && *ptr != (uint8_t)*v)
            fprintf(stderr, "C674x audio state=%u pc=%08x\n", (uint8_t)*v, d->pc);
        // Observe, never supply, the scheduler's current task handle.
        if (write && n == 4 && addr == 0x8116db7c && *v && d->task != *v) {
            d->task = *v;
            if (++d->switches <= 3)
                fprintf(stderr, "C674x native task=%08x pc=%08x\n", *v, d->pc);
        }
        if (write)
            memcpy(ptr, v, n);
        else {
            *v = 0;
            memcpy(v, ptr, n);
        }
        return true;
    }
    if (n == 4 && addr >= 0x08042000 && addr < 0x08042060)
        return timer_io(d, addr - 0x08042000, write, v);
    if (n == 4 && addr >= 0x01848000 && addr < 0x01848400) {
        unsigned k = (addr - 0x01848000) / 4;
        if (write)
            d->mar[k] = *v;
        else
            *v = d->mar[k];
        return true;
    }
    // L2CFG, L1PCFG and L1DCFG use coherent host memory.
    if (n == 4 && (addr == 0x01840000 || addr == 0x01840020 || addr == 0x01840040)) {
        unsigned idx = (addr - 0x01840000) / 32;
        if (write)
            d->cache[idx] = *v;
        else
            *v = d->cache[idx];
        return true;
    }
    if (n == 4 && addr >= 0x01800000 && addr < 0x01800200)
        return dsp_intc(d, addr - 0x01800000, write, v);
    if (n == 4 && addr >= 0x080c8000 && addr < 0x080c8140)
        addr += 0x40000000;
    return n == 4 && dsp_io && dsp_io(addr, write, v);
}

// Invoke only between execute packets. No source may raise an interrupt
// without an actual routed event. IER.NMIE and CSR.GIE both gate INT4..15.
// IRQ handlers and other scheduler tasks have their own SPLOOPW state.
// Reattach a suspended kernel only on return to its original execution context.
static inline void dsp_resume_poll(Dsp *d) {
    if (d->loop)
        return;
    for (unsigned i = d->suspended_count; i; --i) {
        DspPoll *p = &d->suspended[i - 1];
        if (p->resume != d->pc || p->sp != d->r[1][15] || p->task != d->task)
            continue;
        d->loop = p->loop;
        d->condition = p->condition;
        d->repeated = p->repeated;
        d->polling = p->polling;
        d->mask = p->mask;
        d->deferred = p->deferred;
        d->remaining = p->remaining;
        *p = d->suspended[--d->suspended_count];
        d->poll_resumes++;
        return;
    }
}

static inline bool dsp_interrupt(Dsp *d, unsigned lines) {
    d->cr[2] |= lines & 0xfff0;
    unsigned pending = d->cr[2] & d->cr[4] & 0xfff0;
    if (!pending || !(d->cr[1] & 1) || !(d->cr[4] & 2) || d->delay || d->stop)
        return false;
    // A counted SPLOOP owns the interpreter's loop buffer. Keep the IRQ
    // pending until the kernel drains, as for delayed branches. Polling
    // SPLOOPW kernels must remain interruptible while waiting for an event.
    if (d->loop && !d->polling)
        return false;
    // Drain pending writes before the vector uses the interrupted registers.
    for (unsigned i = 0; i < 24; i++)
        if (d->loads[i].when) {
            d->r[d->loads[i].bank][d->loads[i].reg] = d->loads[i].value;
            d->loads[i].when = 0;
        }
    d->active_loads = 0;
    if (d->loop) {
        if (d->suspended_count == sizeof d->suspended / sizeof d->suspended[0]) {
            d->stop = "poll context overflow";
            return false;
        }
        d->suspended[d->suspended_count++] =
            (DspPoll){d->task,     d->r[1][15], d->pc,   d->loop,     d->condition,
                      d->repeated, d->polling,  d->mask, d->deferred, d->remaining};
        d->loop = d->polling = d->mask = d->deferred = d->remaining = 0;
        d->condition = d->repeated = 0;
        if (!d->poll_saves++)
            fprintf(stderr, "C674x suspended polling kernel on interrupt pc=%08x\n", d->pc);
    }
    unsigned vector = __builtin_ctz(pending);
    d->cr[2] &= ~(1u << vector);
    d->cr[6] = d->pc;
    d->cr[1] = (d->cr[1] & ~3u) | 2;
    d->pc = (d->cr[5] & ~1023u) + 32 * vector;
    d->interrupts++;
    return true;
}

static bool dsp_load(Dsp *d, unsigned addr, unsigned n, unsigned bank, unsigned reg) {
    for (unsigned i = 0; i < 24; i++)
        if (!d->loads[i].when) {
            if (!dsp_mem(d, addr, n, false, &d->loads[i].value))
                return false;
            d->active_loads |= 1u << i;
            d->loads[i].when = d->cycles + 5;
            d->loads[i].bank = bank;
            d->loads[i].reg = reg;
            return true;
        }
    return false;
}
// Unaligned load/store instructions access RAM only. Defer both halves
// together, including when the destination is also the address register.
static bool dsp_transfer(Dsp *d, unsigned addr, unsigned bytes, bool store, unsigned bank,
                         unsigned reg, uint32_t *src) {
    d->last_addr = addr;
    uint8_t *ptr = dsp_pointer(d, addr, bytes);
    if (!ptr || reg + bytes / 4 > 32)
        return false;
    if (store) {
        memcpy(ptr, src, bytes);
        return true;
    }
    for (unsigned i = 0; i < bytes / 4; i++) {
        unsigned k = 0;
        while (k < 24 && d->loads[k].when)
            k++;
        if (k == 24)
            return false;
        d->active_loads |= 1u << k;
        d->loads[k].when = d->cycles + 5;
        d->loads[k].bank = bank;
        d->loads[k].reg = reg + i;
        memcpy(&d->loads[k].value, ptr + 4 * i, 4);
    }
    // Log once after both guest words have been read and scheduled.
    if (d->audio && !d->audio_buffer_seen && d->pc == 0x81188a38 && bytes == 8) {
        d->audio_buffer_seen = true;
        fprintf(stderr, "C674x audio buffer=%08x pc=%08x bytes=%u\n", addr, d->pc, bytes);
    }
    return true;
}
static int32_t sext(unsigned v, unsigned bits) {
    return (int32_t)(v << (32 - bits)) >> (32 - bits);
}
// Back-to-back branches each have five delay slots, including branches
// issued while an earlier branch is still in flight.
static void dsp_branch(Dsp *d, unsigned target) {
    if (d->delay) {
        d->pending_target[d->queued] = target;
        d->pending_delay[d->queued++] = 6;
    } else {
        d->target = target;
        d->delay = 6;
    }
}
// TI SPRUFE8B 7.5.3 and H-8. SPMASK bits are L1,L2,S1,S2,D1,D2,M1,M2.
// Only classify formats observed in the replay buffer. A packet can
// include unmasked units, so suppressing the entire packet loses work.
static int dsp_mask_unit(unsigned w, bool small) {
    if (small && ((w & 0xc0e) == 0xc0a || (w & 0xc0e) == 0x00a || (w & 0xc0e) == 0x40a))
        return 2 + (w & 1);
    if (small && ((w & 0x47e) == 0x42e || (w & 0x47e) == 0x402))
        return 2 + (w & 1);
    if (small) {
        if ((w & 6) == 4 || (w & 0x47e) == 0x436 || (w & 0x7e) == 0x76)
            return 4 + (w & 1);
        if ((w & 0x7e) == 0x2e || (w & 0x7e) == 0x4e || (w & 0x7e) == 0x6e || (w & 0x1e) == 0x12)
            return 2 + (w & 1);
        if ((w & 0x40e) == 0x408 || (w & 0x40e) == 0x400 || (w & 0x40e) == 0 || (w & 0x66) == 6 ||
            (w & 0x66) == 0x46 || (w & 0x7e) == 0x26 || w == 0xc966 || w == 0x76c1)
            return w & 1;
    } else {
        if ((w & 0xffc) == 0xe00)
            return 6 + ((w >> 1) & 1);
        if ((w & 0xffc) == 0x8f0)
            return 4 + ((w >> 1) & 1);
        if ((w & 0xffc) == 0xf0)
            return 6 + ((w >> 1) & 1);
        if ((w & 0xc) == 4 || ((w & 0xc) == 0xc && (w >> 28) != 1))
            return 4 + ((w >> 7) & 1);
        if ((w & 0x1c) == 0x18)
            return (w >> 1) & 1;
        if ((w & 0xffc) == 0x8b0 || (w & 0xffc) == 0x9f0 || (w & 0x7c) == 0x40 ||
            (w & 0x7c) == 0x3c)
            return 4 + ((w >> 1) & 1);
        if ((w & 0x3c) == 0x08 || (w & 0x7c) == 0x60 || (w & 0x7c) == 0x50 || (w & 0x7c) == 0x20 ||
            (w & 0x3c) == 0x28 || (w & 0x7c) == 0x48)
            return 2 + ((w >> 1) & 1);
    }
    return -1;
}
// These P0478T wrappers preserve the millisecond timeout in A10 and
// return through a CMPEQ on A4. Observe entry and return, including
// errors the firmware's rate-limited UART logger may never print.
static inline void dsp_observe_wait(Dsp *d, unsigned pc, unsigned word) {
    bool entry = pc == 0x81257660 && word == 0x05bc54f5;
    unsigned ret = entry ? d->r[1][3] : pc;
    unsigned slot = ret == 0x81182778 ? 0 : ret == 0x811ea454 ? 1 : 2;
    if (slot == 2 && ret != 0x811ee4f4)
        return;
    DspWait *w = d->waits + slot;
    if (entry && d->r[1][4] == 15) {
        w->owner = d->task;
        w->start = d->cycles;
    } else if (!entry && word == 0x01900a58 && w->owner && w->owner == d->task) {
        uint64_t elapsed = d->cycles - w->start;
        if (elapsed > w->longest)
            w->longest = elapsed;
        w->owner = 0;
        ++w->completed;
        if (!d->r[0][4] && ++w->misses == 1)
            fprintf(stderr, "C674x 15ms timeout task=%08x pc=%08x cycles=%llu\n",
                    d->task, pc, (unsigned long long)elapsed);
    }
}

#include "j5_dsp_loop.h"

static void dsp_run(Dsp *d, unsigned budget) {
    uint64_t sample = d->advance_audio ? (d->audio_frames + 1) * DSP_SAMPLE_CYCLES : UINT64_MAX;
    bool loop8 = false, loop2 = false;
    uint32_t (*r)[32] = d->r, *cr = d->cr;
    uint32_t old[2][32], word = 0;
    unsigned skip = 0, clocks = 1, parallel = 0, link = 0, kernel = 0, loop_start = 0;
    while (!d->stop && (budget || parallel)) {
        unsigned pc = d->pc, base = pc & ~31u, slot = (pc & 31) / 4;
        bool local = d->audio && dsp_local && pc >= 0x10800000 && pc < 0x10840000;
        if ((!local && (pc < 0x80c00000 || pc >= 0x81460000)) || (pc & 1)) {
            d->stop = "fetch range";
            break;
        }
        unsigned h;
        uint8_t *packet = local ? dsp_local + (base - 0x10800000) : d->ddr + (base - 0x80000000);
        memcpy(&h, packet + 28, 4);
        if (h >> 28 != 14)
            h = 0;
        if (h && slot == 7) {
            d->pc = base + 32;
            continue;
        }
        bool small = (h >> (21 + slot)) & 1;
        if (!small && (pc & 2)) {
            d->stop = "invalid halfword";
            break;
        }
        if (!parallel) {
            // Service a 48 kHz edge before issuing the next execute
            // packet. Previously the amplifier could observe four
            // outstanding samples at once after a busy 50000-cycle run.
            if (d->cycles >= sample && d->audio_enable && d->advance_audio) {
                d->advance_audio(d->cycles);
                sample = (d->audio_frames + 1) * DSP_SAMPLE_CYCLES;
            }
            dsp_interrupt(d, 0);
            if (pc != d->pc)
                continue;
            memcpy(old, r, sizeof old);
            clocks = 1;
            skip = 0;
        }
        word = 0;
        memcpy(&word, packet + (pc & 31), small ? 2 : 4);
        if (d->edma_enabled && (word == 0x05bc54f5 || word == 0x01900a58))
            dsp_observe_wait(d, pc, word);
        // AudioAmpOut compares the CH8 link at 0x09004114 before
        // and after preparing a buffer. Count its two error branches
        // independently of firmware UART rate limiting.
        if (pc == 0x811eafc0 && word == 0x01651011 && d->edma_enabled)
            ++d->amp_start;
        if (pc == 0x811eb700 && word == 0x01642811 && d->edma_enabled)
            ++d->amp_end;
        // P0478T rate-limits CCNT errors. Observe the actual timeout arm
        // after interrupt dispatch, with the preceding PaRAM read as context.
        if (pc == 0x81212a10 && word == 0x020403e2 && d->edma_enabled &&
            d->last_addr >= 0x09004000 && d->last_addr < 0x09004800 &&
            (d->last_addr & 31) == 28) {
            unsigned channel = (d->last_addr - 0x09004000) / 32;
            // Count every error. Separately mark waits on channel 36
            // before its first PaRAM setup and channel 13 enable.
            if (channel == 36 && !d->ch36_programmed && !(d->audio_enable & (1ull << 13)))
                ++d->ccnt_before_setup;
            ++d->ccnt_timeouts;
            if (d->ccnt_timeouts <= 4 || !(d->ccnt_channels & (1ull << channel))) {
                d->ccnt_channels |= 1ull << channel;
                fprintf(stderr, "C674x CCNT timeout channel=%u task=%08x frames=%llu "
                                "cycles=%llu initialized=%u enabled13=%u\n",
                        channel, d->task, (unsigned long long)d->audio_frames,
                        (unsigned long long)d->cycles, d->ch36_programmed,
                        (unsigned)(d->audio_enable >> 13) & 1);
            }
        }
        unsigned cycles = 1;
        parallel = small ? (h >> ((pc & 31) / 2)) & 1 : word & 1;
        int unit = skip ? dsp_mask_unit(word, small) : 0;
        // Preserve the previous limited SPMASK classifier for boards without
        // the audio devices. Correct L2 replay starts the full DSP service.
        if (skip && !d->audio && small && (word & 0x8c05) == 0x8c05)
            unit = 4 + (word & 1);
        if (unit < 0) {
            d->stop = "unknown masked unit";
            break;
        }
        if (skip & (1u << unit)) {
            // This unit ran during loop loading only.
        } else if (small) {
            unsigned s = word & 1, x = s ^ (word >> 12 & 1), hi = (h >> 19 & 1) * 16;
            unsigned a = word >> 13, b = (word >> 7) & 7, c = (word >> 4) & 7;
            unsigned v = old[s][a + hi], w = old[x][b + hi];
            if ((word & 0x606) == 0x204 && (h & 0x60000) == 0x60000) {
                unsigned addr = old[s][4 + (b & 3)] + 4 * (a | ((word >> 8) & 8));
                unsigned bank = word >> 12 & 1;
                if (!dsp_transfer(d, addr, 4, !(word & 8), bank, c + hi, &old[bank][c + hi]))
                    goto memfail;
            } else if ((word & 0xce06) == 0x0c04 && (h & 0x40000)) {
                unsigned ptr = 4 + (b & 3), bank = word >> 12 & 1, reg = (c & 6) + hi;
                if (!dsp_transfer(d, old[s][ptr], 8, !(word & 8), bank, reg, &old[bank][reg]))
                    goto memfail;
                // Header NOP count covers load latency, including both halves of LDNDW.
                if ((word & 8) && (h & 0x100000))
                    cycles = 5;
                r[s][ptr] = old[s][ptr] + 8 * (1 + (a & 1));
            } else if ((word & 0xe0e) == 0x60c && (h & 0x60000) == 0x20000) {
                unsigned active = d->active_loads;
                if (!dsp_load(d, old[s][4 + (b & 3)] + 2 * old[s][a + hi], 2, word >> 12 & 1,
                              c + hi))
                    goto memfail;
                unsigned k = __builtin_ctz(d->active_loads ^ active);
                if (h & 0x10000)
                    d->loads[k].value = (int16_t)d->loads[k].value;
                if (h & 0x100000)
                    cycles = 5;
            } else if ((word & 0xe06) == 0x404 && (h & 0x40000)) {
                unsigned bank = word >> 12 & 1, reg = (c & 6) + hi;
                unsigned addr = old[s][4 + (b & 3)] + (word & 16 ? 1 : 8) * old[s][a + hi];
                if (!dsp_transfer(d, addr, 8, !(word & 8), bank, reg, &old[bank][reg]))
                    goto memfail;
                // Header NOP count covers load latency, including both halves of LDNDW.
                if ((word & 8) && (h & 0x100000))
                    cycles = 5;
            } else if ((word & 0xce0e) == 0x0c0c && !(h & 0x40000)) {
                unsigned ptr = 4 + (b & 3);
                if (!dsp_load(d, old[s][ptr], 4, word >> 12 & 1, c + hi))
                    goto memfail;
                r[s][ptr] = old[s][ptr] + 4 * (1 + (a & 1));
                if (h & 0x100000)
                    cycles = 5;
            } else if ((word & 0xcc0e) == 0x0c04 && !(h & 0x40000)) {
                unsigned ptr = 4 + (b & 3);
                unsigned bytes = (word & 0x200) ? (h & 0x20000 ? 2 : 1) : 4;
                if (!dsp_mem(d, old[s][ptr], bytes, true, &old[word >> 12 & 1][c + hi]))
                    goto memfail;
                r[s][ptr] = old[s][ptr] + bytes * (1 + (a & 1));
            } else if ((word & 0x60e) == 0x204 && !(h & 0x60000)) {
                if (!dsp_mem(d, old[s][4 + (b & 3)] + (a | ((word >> 8) & 8)), 1, true,
                             &old[word >> 12 & 1][c + hi]))
                    goto memfail;
            } else if ((word & 0xd47e) == 0x9026)
                r[s][word >> 11 & 1] = (a & 1) < old[s][b + hi];
            else if (((word & 0x60e) == 0x20c) && (h & 0x60000) == 0x20000) {
                if (!dsp_load(d, old[s][4 + (b & 3)] + 2 * (a | ((word >> 8) & 8)), 2,
                              word >> 12 & 1, c + hi))
                    goto memfail;
            } else if ((word & 0xc0e) == 0x00a && !(h & 0x8000))
                r[s][c + hi] = v + w;
            else if ((word & 0xff7f) == 0x8c66 && !d->loop) {
                if (old[0][0])
                    loop_start = 3;
            } else if (((word & 0xbc7f) == 0x0c67) && !d->loop) {
                loop8 = d->edma_enabled && word == 0x0fe7;
                loop_start = 3;
            } else if ((word == 0xdaef || word == 0xda6f || word == 0xdb6f) && loop_start == 3)
                cr[13] = old[1][b];
            else if (word == 0x1d45) {
                if (!dsp_mem(d, old[1][6], 4, true, &old[1][4]))
                    goto memfail;
                r[1][6] += 4;
            } else if ((word == 0x1ce6 || word == 0x1c66 || word == 0x5c66 || word == 0xdc66) &&
                       d->loop && !d->polling) {
                kernel = 1;
            } else if (word == 0x965b)
                r[1][5] = old[0][4] << 4;
            else if ((word & 0x1c7e) == 0x1862)
                r[s][a + hi] = old[s][b + hi] & 255;
            else if (word == 0x91a2)
                r[0][3] = old[0][3] | (1u << 20);
            else if (word == 0x2d54 || word == 0x2dd4) {
                unsigned k = 4 + (b & 3);
                if (!dsp_transfer(d, old[0][k], 8, true, 0, 4, &old[0][4]))
                    goto memfail;
                r[0][k] += 16;
            } else if (word == 0x1e2e || word == 0x1cae)
                r[s][b + hi] = old[s][b + hi] + 24;
            else if (word == 0x3d85 || word == 0x3d05) {
                unsigned k = 4 + (b & 3);
                if (!dsp_transfer(d, old[1][k], 8, true, 1, 16, &old[1][16]))
                    goto memfail;
                r[1][k] += 16;
            } else if ((word & 0x60e) == 0x204 && (h & 0x20000)) {
                if (!dsp_mem(d, old[s][4 + (b & 3)] + 2 * (a | ((word >> 8) & 8)), 2, true,
                             &old[word >> 12 & 1][c + hi]))
                    goto memfail;
            } else if (word == 0x0e34) {
                if (!dsp_mem(d, old[0][4], 1, true, &old[0][3]))
                    goto memfail;
                r[0][4]++;
            } else if ((word & 0x1c7e) == 0x862)
                r[s][a + hi] = (int8_t)old[s][b + hi];
            else if (word == 0x0e3c) {
                if (!dsp_load(d, old[0][4], 1, 0, 3))
                    goto memfail;
                r[0][4]++;
                if (h & 0x100000)
                    cycles = 5;
            } else if ((word == 0x1ec5 || word == 0x1f45) && !(h & 0x60000)) {
                // STB .D2T2 B4,*B5++(1) or *B6++(1). Commit only after a valid store.
                unsigned base_reg = 4 + (b & 3);
                if (!dsp_mem(d, old[1][base_reg], 1, true, &old[1][4]))
                    goto memfail;
                r[1][base_reg] = old[1][base_reg] + 1;
            } else if ((word & 0x1c7e) == 0x1062)
                r[s][a + hi] = (uint16_t)old[s][b + hi];
            else if ((word & 0x1c7e) == 0x62)
                r[s][a + hi] = (int16_t)old[s][b + hi];
            else if (word == 0x40b7)
                r[1][2] = old[1][2] + old[1][1];
            else if ((word & 0xc0e) == 0xc0a && !(h & 0x8000))
                r[s][c + hi] = (int32_t)w >> a;
            else if ((word & 0x47e) == 0x442)
                r[s][b + hi] = old[s][b + hi] >> (a | ((word >> 8) & 24));
            else if (word == 0xa3b7)
                r[1][5] = old[1][5] + old[1][7];
            else if (word == 0xe483)
                r[1][1] = old[1][1] << 7;
            else if (word == 0x2cc3)
                r[1][1] = old[1][1] >> 9;
            else if ((word & 0x1c7e) == 0x462) {
                unsigned sh = v & 63;
                r[s][b + hi] = sh < 32 ? w << sh : 0;
            } else if (word == 0x92ae)
                r[s][a + hi] = v + w;
            else if (word == 0x3c66 && !d->loop)
                skip = 0;
            else if ((word & 0xfc7f) == 0xb051) {
                int64_t z = (int64_t)(int32_t)v + (int32_t)w;
                if (z > INT32_MAX || z < INT32_MIN)
                    cr[1] |= 512;
                r[s][a + hi] = z > INT32_MAX ? INT32_MAX : z < INT32_MIN ? INT32_MIN : z;
            } else if (word == 0x6602)
                r[0][4 + hi] = old[0][4 + hi] << 3;
            else if ((word & 0x606) == 0x204 && (h & 0x60000) == 0x40000) {
                unsigned addr = old[s][4 + (b & 3)] + 4 * (a | ((word >> 8) & 8));
                if (word & 8) {
                    if (!dsp_load(d, addr, 4, word >> 12 & 1, c + hi))
                        goto memfail;
                } else if (!dsp_mem(d, addr, 4, true, &old[word >> 12 & 1][c + hi]))
                    goto memfail;
            } else if (word == 0xfd82)
                r[0][3] = old[0][3] << 31;
            else if (word == 0xdba2)
                r[0][7] = old[0][7] | (1u << 30);
            else if ((word & 0x47e) == 0x402)
                r[s][b + hi] = old[s][b + hi] << (a | ((word >> 8) & 24));
            else if ((word & 0xfc7e) == 0x9002)
                r[s][hi] = (old[s][b + hi] >> 11) & 1;
            else if ((word & 0xe0e) == 0x60c && !(h & 0x60000)) {
                unsigned addr = old[s][4 + (b & 3)] + old[s][a + hi];
                if (!dsp_load(d, addr, 1, word >> 12 & 1, c + hi))
                    goto memfail;
                if (h & 0x10000)
                    for (unsigned i = 0; i < 24; i++)
                        if (d->loads[i].when == d->cycles + 5 && d->loads[i].reg == c + hi &&
                            d->loads[i].bank == (word >> 12 & 1))
                            d->loads[i].value = (int8_t)d->loads[i].value;
            } else if (word == 0x4e75 || word == 0x4e34) {
                unsigned addr = old[s][4] - 1;
                if (!dsp_mem(d, addr, 1, true, &old[0][c]))
                    goto memfail;
                r[s][4] = addr;
            } else if ((word & 0x40e) == 0 && !(h & 0x4000)) {
                if (!(s && d->mask && d->remaining != cr[13]))
                    r[s][c + hi] = word & 0x800 ? v - w : v + w;
            } else if ((word & 0x8c07) == 0x8c05) {
                unsigned addr = old[1][15] + 4 * ((b << 2) | (a & 3)), bank = word >> 12 & 1;
                if (word & 8) {
                    if (!dsp_load(d, addr, 4, bank, c + hi))
                        goto memfail;
                } else if (!dsp_mem(d, addr, 4, true, &old[bank][c + hi]))
                    goto memfail;
                if ((word & 8) && (h & 0x100000))
                    cycles = 5;
            } else if (word == 0xde33)
                r[1][4] = 190;
            else if ((word & 0x147e) == 0x26)
                r[s][word >> 11 & 1] = a == old[s][b + hi];
            else if ((word & 0x747e) == 0x1026)
                r[s][word >> 11 & 1] = (int32_t)old[s][b + hi] > 0;
            else if ((word & 0x1e) == 0x12)
                r[s][b + hi] = a | ((word >> 8) & 24) | (word & 96) | ((word >> 3) & 128);
            else if ((word & 0xe0e) == 0x604 && (h & 0x60000) == 0x20000) {
                // Compact indexed STH, including parallel STH .D1T2 at 0x813d3146.
                if (!dsp_mem(d, old[s][4 + (b & 3)] + 2 * old[s][a + hi], 2, true,
                             &old[word >> 12 & 1][c + hi]))
                    goto memfail;
            } else if ((word & 0xe0e) == 0x604 && !(h & 0x20000)) {
                if (!dsp_mem(d, old[s][4 + (b & 3)] + old[s][a + hi], 1, true,
                             &old[word >> 12 & 1][c + hi]))
                    goto memfail;
            } else if ((word & 0xe0e) == 0x404 && !(h & 0x40000)) {
                if (!dsp_mem(d, old[s][4 + (b & 3)] + 4 * old[s][a + hi], 4, true,
                             &old[word >> 12 & 1][c + hi]))
                    goto memfail;
            } else if (word == 0x875c || ((word & 0xe0e) == 0x40c && !(h & 0x40000))) {
                if (!dsp_load(d, old[s][4 + (b & 3)] + 4 * old[s][a + hi], 4, word >> 12 & 1,
                              c + hi))
                    goto memfail;
            } else if ((word & 0x606) == 4 && !(h & 0x40000) && !(word & 8)) {
                unsigned off = a | ((word >> 8) & 8), addr = old[s][4 + (b & 3)] + off * 4;
                if (!dsp_mem(d, addr, 4, true, &old[word >> 12 & 1][c + hi]))
                    goto memfail;
            } else if ((word & 0x60e) == 0xc && !(h & 0x40000)) {
                unsigned off = a | ((word >> 8) & 8);
                if (!dsp_load(d, old[s][4 + (b & 3)] + off * 4, 4, word >> 12 & 1, c + hi))
                    goto memfail;
                if (h & 0x100000)
                    cycles = 5;
            } else if ((word & 0x1c66) == 0x1866 && a < 4)
                r[s][b + hi] = a == 3 ? old[s][b + hi] - 1 : a;
            else if (word == 0x83ca)
                r[0][4] = v + w;
            else if ((word & 0x187f) == 0x6f && d->queued < 6) {
                dsp_branch(d, old[1][(word >> 7) & 15]);
                cycles += a;
            } else if ((word & 0x47e) == 0x422)
                r[s][b + hi] = (int32_t)old[s][b + hi] >> (((word >> 8) & 24) + a);
            else if ((word & 0x47e) == 0x42)
                r[s][b + hi] = old[s][b + hi] & ~(1u << (((word >> 8) & 24) + a));
            else if ((word & 0x47e) == 0x22)
                r[s][b + hi] = old[s][b + hi] | (1u << (((word >> 8) & 24) + a));
            else if (word == 0x0de4) {
                if (!dsp_mem(d, old[0][7], 4, true, &old[0][6]))
                    goto memfail;
                r[0][7] += 4;
            } else if (word == 0x2442)
                r[s][hi] = old[s][hi] >> 1;
            else if ((word & 0xc7e) == 0x36)
                r[s][a + hi] = v + w;
            else if (word == 0x1836)
                r[0][0] = old[0][0] - old[1][0];
            else if (word == 0xebe3)
                r[1][7] = (int8_t)old[1][7];
            else if (word == 0x76c1)
                r[1][4] = old[0][5] + 3;
            else if ((word & 0xc0e) == 0x80a && !(h & 0x8000))
                r[s][c + hi] = v - w;
            else if (word == 0xaa37)
                r[1][5] = old[1][5] - old[1][4];
            else if ((word & 0xd47e) == 0x5026)
                r[s][word >> 11 & 1] = (int32_t)old[s][b + hi] < (int)(a & 1);
            else if ((word & 0xc7e) == 0x82e)
                r[s][a + hi] = v - w;
            else if ((word & 0x47e) == 0x042e)
                r[s][b + hi] = old[s][b + hi] + (a | ((word >> 8) & 24));
            else if ((word & 0x1c7f) == 0x0c77)
                r[1][15] = old[1][15] + (word & 128 ? -4 : 4) * (a | ((word >> 5) & 24));
            else if ((word & 0x606) == 4 && (h & 0x40000)) {
                unsigned off = a | ((word >> 8) & 8),
                         addr = old[s][4 + (b & 3)] + off * ((word & 16) ? 1 : 8);
                unsigned reg = (c & 6) + hi, bank = word >> 12 & 1;
                if (!dsp_transfer(d, addr, 8, !(word & 8), bank, reg, &old[bank][reg]))
                    goto memfail;
                // Header NOP count covers load latency, including both halves of LDNDW.
                if ((word & 8) && (h & 0x100000))
                    cycles = 5;
            } else if (word == 0x0f5c) {
                if (!dsp_load(d, old[0][6], 1, 0, 5))
                    goto memfail;
                r[0][6]++;
            } else if (word == 0x9ae2 || word == 0x7ae2)
                r[0][a] = old[0][5] & 255;
            else if ((word & 0x47e) == 0x436)
                r[s][b + hi] = old[1][15] + 4 * (a | ((word >> 8) & 24));
            else if ((word & 0x47e) == 2)
                r[s][hi] = (old[s][b + hi] >> (31 - (((word >> 8) & 24) + a))) & 1;
            else if ((word & 0xc0e) == 0x40a && !(h & 0x8000))
                r[s][c + hi] = w << (a == 0 ? 16 : a == 7 ? 8 : a);
            else if ((word & 0xfc66) == 0xf866)
                r[s][b + hi] = old[s][b + hi] ^ 1;
            else if ((word & 0xf87f) == 0xd86f)
                cr[13] = old[1][(word >> 7) & 15];

            else if ((word == 0x0c66 || word == 0x0ce6) && !d->loop && cr[13]) {
                loop_start = 1;
                d->remaining = cr[13];
            } else if ((word & 0x3c7e) == 0x2c66 && d->polling) {
                skip = d->repeated ? ((word & 1) | ((word >> 6) & 14) | ((word >> 10) & 48)) : 0;
            } else if ((word & 0x3c7e) == 0x2c66 && d->loop) {
                skip = d->remaining < cr[13] + d->deferred
                           ? ((word & 1) | ((word >> 6) & 14) | ((word >> 10) & 48))
                           : 0;
            } else if (word == 0x2ce6 && d->loop) {
                d->mask = 1;
            } else if (word == 0x1c66 && d->polling) {
                unsigned p = d->condition >> 1;
                if (p && (!!old[p <= 3][p <= 3   ? p - 1
                                        : p == 6 ? 0
                                                 : p - 3] != (d->condition & 1))) {
                    kernel = 2;
                    d->repeated = 1;
                } else {
                    d->polling = 0;
                    d->loop = 0;
                    d->mask = 0;
                }
            } else if ((word == 0x1c67 || word == 0x1ce7 || word == 0x1e67 || word == 0x1d67 ||
                        word == 0x1e66 || word == 0x9c67) &&
                       d->loop) {
                kernel = 1;
            } else if (word == 0x3d45) {
                unsigned addr = old[1][6];
                if (!dsp_mem(d, addr, 4, true, &old[1][4]) ||
                    !dsp_mem(d, addr + 4, 4, true, &old[1][5]))
                    goto memfail;
                r[1][6] = addr + 16;
            } else if ((word & 0x87f) == 0x77) {
                unsigned bank = word >> 12 & 1, reg = word >> 7 & 15, load = word >> 14 & 1;
                unsigned n = word & 0x8000 ? 8 : 4, delta = n * (1 + (word >> 13 & 1));
                unsigned sp = old[1][15] + (load ? delta : 0);
                if (!dsp_pointer(d, sp, n) || (sp & (n - 1)) || (n == 8 && reg % 2)) {
                    d->stop = "stack range";
                    break;
                }
                for (unsigned j = 0; j < n / 4; j++) {
                    if (load) {
                        if (!dsp_load(d, sp + 4 * j, 4, bank, reg + j))
                            goto memfail;
                    } else if (!dsp_mem(d, sp + 4 * j, 4, true, &old[bank][reg + j]))
                        goto memfail;
                }
                r[1][15] = sp - (load ? 0 : delta);
                if (load && (h & 0x100000))
                    cycles = 5;
            } else if ((word & 0x40e) == 0x408) {
                unsigned k = (word >> 5 & 3) | (word >> 9 & 4);
                unsigned vals[] = {
                    v & w,    v | w, v ^ w, v == w, (int32_t)v<(int32_t)w, (int32_t)v>(int32_t) w,
                    v<w, v> w};
                r[s][word >> 4 & 1] = vals[k];
            } else if ((word & 0x66) == 6 || (word & 0x66) == 0x46) {
                unsigned ext = (word >> 7) & 24;
                if (word & 64)
                    r[s][a + ext] = w;
                else
                    r[s][a + hi] = old[x][b + ext];
            } else if ((word & 0x47e) == 0x16 && !(word & 0x800)) {
                r[s][a + hi] = w;
            } else if ((word & 0x40e) == 0x400 && !(h & 0x4000)) {
                unsigned k = a | ((word >> 8) & 8);
                r[s][c + hi] = w + (k ? sext(k, 4) : 8);
            } else if ((word & 0x47e) == 0x426) {
                r[s][b + hi] = sext(a | ((word >> 8) & 24), 5);
            } else if ((word & 0x1c66) == 0x0866) {
                if ((!!old[word >> 15][0]) != (word >> 14 & 1))
                    r[s][b + hi] = a & 1;
            } else if ((word & 0x3e) == 0x1a && (h & 0x8000) && !d->delay) {
                link = 1 + s;
                d->target = base + 4 * sext(word >> 6, 10);
                d->delay = cycles = 6;
            } else if ((word & 0xc02e) == 0xc02a && (h & 0x8000) && d->queued < 6) {
                if (!!old[s][0] != (word >> 4 & 1)) {
                    dsp_branch(d, base + 2 * ((word >> 6) & 255));
                }
                cycles = 6;
                // Sbu8 is an unsigned forward displacement with five slots.
                // Decode before Sbs7, which uses signed displacement and N3.
            } else if ((word & 0xc03e) == 0xc00a && (h & 0x8000) && d->queued < 6) {
                dsp_branch(d, base + 2 * ((word >> 6) & 255));
                cycles = 6;
            } else if ((word & 0x3e) == 0xa && (h & 0x8000) && d->queued < 6) {
                dsp_branch(d, base + 2 * sext(word >> 6, 7));
                cycles += a;
            } else if ((word & 0x2e) == 0x2a && (h & 0x8000) && d->queued < 6) {
                if (!!old[s][0] != (word >> 4 & 1)) {
                    dsp_branch(d, base + 2 * sext(word >> 6, 7));
                }
                cycles += a;
            } else if ((word & 0x1fff) == 0x0c6e) {
                cycles += a;
            } else if ((word & 0x60e) == 0x20c && !(h & 0x60000)) {
                unsigned off = a | ((word >> 8) & 8);
                if (!dsp_load(d, old[s][4 + (b & 3)] + off, 1, word >> 12 & 1, c + hi))
                    goto memfail;
                if (h & 0x10000)
                    for (unsigned i = 0; i < 24; i++)
                        if (d->loads[i].when == d->cycles + 5 && d->loads[i].reg == c + hi &&
                            d->loads[i].bank == (word >> 12 & 1))
                            d->loads[i].value = (int8_t)d->loads[i].value;
                if (h & 0x100000)
                    cycles = 5;
            } else {
                d->stop = "compact opcode";
                break;
            }
            d->compact++;
        } else {
            unsigned pred = word >> 28, side = word >> 1 & 1, dst = word >> 23 & 31;
            unsigned src = word >> 18 & 31, imm = word >> 7 & 65535;
            unsigned op = word & 0x0ffffffe, *out = &r[side][dst];
            unsigned val = old[side ^ (word >> 12 & 1)][src], u = word >> 13 & 31;
            if ((pred == 1 && (op & 0xffc) != 0x670 && (op & 0x7c) != 0x10 && op != 0x4000 &&
                 op != 0x6000 && (op & 0x7c) != 0x5c && (op & 0x7c) != 0x3c &&
                 (op & 0x7c) != 0x7c) ||
                pred >= 14) {
                d->stop = "predicate";
                break;
            }
            unsigned p = pred >> 1;
            if ((h & 0x100000) && (op & 0xc) == 4 && ((0x57 >> (word >> 4 & 7)) & 1))
                cycles = 5;
            if (pred == 1 && (op & 0xffc) == 0x670) {
                int64_t x = ((int64_t)(int32_t)old[side][u] * (int32_t)val) >> 31;
                unsigned k = 0;
                while (k < 24 && d->loads[k].when)
                    k++;
                if (k == 24)
                    goto memfail;
                d->active_loads |= 1u << k;
                d->loads[k].when = d->cycles + 4;
                d->loads[k].bank = side;
                d->loads[k].reg = dst;
                d->loads[k].value = x > INT32_MAX ? INT32_MAX : x;
                if (x > INT32_MAX)
                    cr[1] |= 1u << 9;
            } else if (pred == 1 && (op & 0x7c) == 0x5c)
                *out = old[1][14 + (word >> 7 & 1)] + 2 * ((word >> 8) & 32767);
            else if (pred == 1 && (op & 0x7c) == 0x3c)
                *out = old[1][14 + (word >> 7 & 1)] + ((word >> 8) & 32767);
            else if (pred == 1 && (op & 0x7c) == 0x7c)
                *out = old[1][14 + (word >> 7 & 1)] + 4 * ((word >> 8) & 32767);
            else if (pred == 1 && op == 0x4000) {
                d->sgie = cr[1] & 1;
                cr[1] &= ~1u;
            } else if (pred == 1 && op == 0x6000) {
                cr[1] = (cr[1] & ~1u) | d->sgie;
            } else if (pred == 1 && !d->delay) {
                link = 1 + side;
                d->target = base + sext(word >> 7, 21) * 4;
                d->delay = cycles = 6;
            } else if (pred && (!!old[p <= 3][p <= 3 ? p - 1 : p == 6 ? 0 : p - 3] == (pred & 1))) {
                // Predication suppresses the branch but not BNOP delay slots.
                if ((op & 0x1ffc) == 0x120 || (op & 0xffc) == 0x360)
                    cycles += u & 7;
            } else if ((op & 0xffc) == 0x570 && !(dst & 1)) {
                uint64_t product = (int64_t)(int16_t)old[side][u] * (int32_t)val;
                out[0] = product;
                out[1] = product >> 32;
            } else if ((op & 0x3fffc) == 0xa358) {
                *out = sext(src, 5);
            } else if ((op & 0x3effc) == 0x3a0) {
                if (dst == 3)
                    cr[2] &= ~val;
                else if (dst == 2)
                    cr[2] |= val;
                else if (dst == 10) {
                    // SPRUFE8B 2.9.14. First write starts the time stamp
                    // counter on the next cycle. Later writes cannot reset it.
                    if (!d->tsc_start)
                        d->tsc_start = d->cycles + 1;
                } else if (dst != 11)
                    cr[dst] = val;
            } else if ((op & 0x3c) == 0x28) {
                *out = word & 64 ? (old[side][dst] & 65535) | (imm << 16) : (uint32_t)(int16_t)imm;
            } else if (op == 0x07bf09f2)
                *out = old[1][15] & ~7u;
            else if ((op & 0xffc) == 0xa78)
                *out = old[side][u] == val;
            else if ((op & 0xffc) == 0xa58)
                *out = val == (uint32_t)sext(u, 5);
            else if ((op & 0xffc) == 0xaf0 || (op & 0xffc) == 0x58 || (op & 0xffc) == 0x1a0)
                *out = val + sext(u, 5);
            else if ((op & 0xffc) == 0x6a0 || (op & 0xffc) == 0xfd8)
                *out = val | sext(u, 5);
            else if ((op & 0xffc) == 0xf8 || (op & 0xffc) == 0x5e0) {
                if (!side || !d->mask || d->remaining == cr[13])
                    *out = old[side][u] - val;
            } else if (((op & 0xffc) == 0x570 || (op & 0xffc) == 0x630 || (op & 0xffc) == 0x670) &&
                       !(dst & 1)) {
                uint64_t product =
                    (op & 0xffc) == 0x570
                        ? (uint64_t)((int64_t)(int32_t)old[side][u] * (int32_t)val)
                        : (uint64_t)old[side][u] *
                              ((op & 0xffc) == 0x670 ? (uint64_t)(int64_t)(int32_t)val : val);
                for (unsigned j = 0; j < 2; j++) {
                    unsigned k = 0;
                    while (k < 24 && d->loads[k].when)
                        k++;
                    if (k == 24)
                        goto memfail;
                    d->active_loads |= 1u << k;
                    d->loads[k].when = d->cycles + 4;
                    d->loads[k].bank = side;
                    d->loads[k].reg = dst + j;
                    d->loads[k].value = product >> (32 * j);
                }
            } else if ((op & 0xffc) == 0x800)
                *out = old[side][u] * val;
            else if (op == 0x0298ae82)
                *out = (uint32_t)((int32_t)(uint16_t)old[side][u] * (int16_t)val);
            else if ((op & 0xffc) == 0x9d8)
                *out = u > val;
            else if ((op & 0xffc) == 0xab0 || (op & 0xffc) == 0x78 || (op & 0xffc) == 0x1e0)
                *out = old[side][u] + val;
            else if ((op & 0xffc) == 0xbf8)
                *out = old[side][u] < val;
            else if ((op & 0xffc) == 0x9f8)
                *out = old[side][u] > val;
            else if ((op & 0xffc) == 0xbd8)
                *out = u < val;
            else if ((op & 0xffc) == 0xd8)
                *out = sext(u, 5) - val;
            else if ((op & 0xffc) == 0xf58 || (op & 0xffc) == 0x7a0 || (op & 0xffc) == 0x9f0)
                *out = sext(u, 5) & val;
            else if ((op & 0xffc) == 0xf98)
                *out = old[side][u] & ~val;
            else if ((op & 0x1ffc) == 0x1020 && d->queued < 6) {
                if ((int32_t)old[side][dst] >= 0) {
                    dsp_branch(d, base + sext(word >> 13, 10) * 4);
                }
                *out = old[side][dst] - 1;
            } else if ((op & 0xffc) == 0xf78 || (op & 0xffc) == 0x7e0)
                *out = old[side][u] & val;
            else if ((op & 0xffc) == 0xff8 || (op & 0xffc) == 0x6e0)
                *out = old[side][u] | val;
            else if ((op & 0xffc) == 0x8f0)
                *out = val | sext(u, 5);
            else if ((op & 0xffc) == 0xce0)
                *out = old[side][u] < 32 ? val << old[side][u] : 0;
            else if ((op & 0xffc) == 0xca0)
                *out = val << u;
            else if ((op & 0xffc) == 0x9a0)
                *out = val >> u;
            else if ((op & 0xffc) == 0x018 || (op & 0xffc) == 0xff0)
                *out = (old[side][u] << 16) | (val & 65535);
            else if ((op & 0xffc) == 0xd18) {
                unsigned z = old[side][u];
                *out =
                    ((z & 0xff0000) << 8) | ((z & 255) << 16) | ((val >> 8) & 0xff00) | (val & 255);
            } else if ((op & 0xffc) == 0xda0)
                *out = (int32_t)val >> u;
            else if ((op & 0xffc) == 0x2f8)
                *out = old[side ^ (word >> 12 & 1)][u] - old[side][src];
            else if ((op & 0xffc) == 0x840)
                *out = old[side][src] + old[side][u];
            else if ((op & 0xffc) == 0x9e0)
                *out = old[side][u] < 32 ? val >> old[side][u] : 0;
            else if ((op & 0xffc) == 0xaf8)
                *out = (int32_t)old[side][u] < (int32_t)val;
            else if ((op & 0xfc) == 0xc8)
                *out = old[side][src] & ~((~0u << u) & (~0u >> (31 - (word >> 8 & 31))));
            else if ((op & 0xfc) == 0x88)
                *out = old[side][src] | ((~0u << u) & (~0u >> (31 - (word >> 8 & 31))));
            else if ((op & 0x1ffc) == 0x1dc0)
                *out = old[side][src] - 4 * u;
            else if ((op & 0x1ffc) == 0x1d40)
                *out = old[side][src] + 4 * u;
            else if ((op & 0x1ffc) == 0x1cc0)
                *out = old[side][src] - 4 * old[side][u];
            else if ((op & 0x1ffc) == 0x1c40)
                *out = old[side][src] + 4 * old[side][u];
            else if ((op & 0xffc) == 0x398)
                *out = (old[side][u] & 0xffff0000) | (val & 65535);
            else if ((op & 0xffc) == 0xd58) {
                unsigned pattern = u & 1 ? val : ~val;
                *out = pattern ? __builtin_clz(pattern) : 32;
            } else if ((op & 0xffc) == 0xd70)
                *out = val - old[side][u];
            else if ((op & 0xffc) == 0xbb0)
                *out = old[side][u] ^ val;
            else if ((op & 0xffc) == 0xb60 && u == (src & 30) && !(dst & 1)) {
                double x;
                memcpy(&x, &old[side][u], 8);
                x = 1.0 / x;
                uint64_t bits;
                memcpy(&bits, &x, 8);
                if ((bits >> 52 & 2047) != 2047)
                    bits = (bits + (1ull << 43)) & ~((1ull << 44) - 1);
                memcpy(out, &bits, 8);
            } else if ((op & 0x3effc) == 0x158) {
                float x;
                memcpy(&x, &val, 4);
                x = __builtin_nearbyintf(x);
                *out = x >= 2147483648.0f ? INT32_MAX : x > INT32_MIN ? (int32_t)x : INT32_MIN;
            } else if ((op & 0xffc) == 0x358)
                *out = val == 0x80000000 ? INT32_MAX : (int32_t)val < 0 ? -val : val;
            else if ((op & 0xffc) == 0x5a0)
                *out = sext(u, 5) - val;
            else if ((op & 0x3effc) == 0xc78) {
                unsigned bits = (int32_t)val < 0 ? ~val : val;
                *out = bits ? __builtin_clz(bits) - 1 : 31;
            } else if ((op & 0x1ffc) == 0x1b40)
                *out = old[side][src] + 2 * u;
            else if ((op & 0xffc) == 0x580)
                *out = (int32_t)(int16_t)(old[side][u] >> 16) * (uint16_t)val;
            else if ((op & 0xffc) == 0x6b0) {
                int shift = sext(old[side][u], 6);
                int64_t x = (int32_t)val;
                x = shift < 0 ? x * (1LL << -shift) : x >> shift;
                *out = x > INT32_MAX ? INT32_MAX : x < INT32_MIN ? INT32_MIN : x;
                if (x > INT32_MAX || x < INT32_MIN)
                    cr[1] |= 1u << 9;
            } else if ((op & 0xffc) == 0xd00) {
                int64_t x = 2LL * (int16_t)old[side][u] * (int16_t)val;
                *out = x > INT32_MAX ? INT32_MAX : x;
                if (x > INT32_MAX)
                    cr[1] |= 1u << 9;
            } else if ((op & 0xffc) == 0xe80)
                *out = (uint16_t)old[side][u] * (int32_t)(int16_t)val;
            else if ((op & 0xffc) == 0xf80)
                *out = (old[side][u] & 65535u) * (uint16_t)val;
            else if ((op & 0xffc) == 0x980)
                *out = (int32_t)(int16_t)old[side][u] * (uint16_t)(val >> 16);
            else if ((op & 0x3effc) == 0x340f0 && d->active_loads != 0xffffff) {
                unsigned i = __builtin_ctz(~d->active_loads);
                d->loads[i].value = val;
                d->loads[i].when = d->cycles + 5;
                d->loads[i].bank = side;
                d->loads[i].reg = dst;
                d->active_loads |= 1u << i;
            } else if ((op & 0xffc) == 0x7b0)
                *out = (val << u) | (val >> ((-u) & 31));
            else if (op == 0x32000)
                skip = 0;
            else if ((op & 0xffc) == 0xf00)
                *out = sext(u, 5) * (uint16_t)val;
            else if ((op & 0xffc) == 0xc80)
                *out = (int32_t)(int16_t)old[side][u] * (int16_t)val;
            else if ((op & 0xffc) == 0x830)
                *out = old[side][u] & ~val;
            else if ((op & 0xffc) == 0xb20 && u == (src & 30) && !(dst & 1)) {
                out[0] = old[side][src & 30];
                out[1] = old[side][src | 1] & 0x7fffffff;
            } else if ((op & 0xffc) == 0xa20 || (op & 0xffc) == 0xaa0 || (op & 0xffc) == 0xa60) {
                double left, right;
                memcpy(&left, &old[side][u & 30], 8);
                memcpy(&right, &old[side ^ (word >> 12 & 1)][src & 30], 8);
                *out = (op & 0xffc) == 0xaa0   ? left < right
                       : (op & 0xffc) == 0xa20 ? left == right
                                               : left > right;
            } else if ((op & 0x3effc) == 0x738 && !(dst & 1)) {
                double result = (int32_t)val;
                memcpy(out, &result, 8);
            } else if ((op & 0xffc) == 0x038 && u == (src & 30)) {
                double x;
                memcpy(&x, &old[side][u], 8);
                *out = x >= INT32_MAX ? INT32_MAX : x > INT32_MIN ? (int32_t)x : INT32_MIN;
            } else if ((op & 0xffc) == 0xf20)
                *out = val & 0x7fffffff;
            else if ((op & 0xffc) == 0x278 || (op & 0xffc) == 0x820) {
                int64_t x = (int64_t)(int32_t)old[side][u] + (int32_t)val;
                if (x > INT32_MAX || x < INT32_MIN)
                    cr[1] |= 1u << 9;
                *out = x > INT32_MAX ? INT32_MAX : x < INT32_MIN ? INT32_MIN : x;
            } else if ((op & 0xffc) == 0xb30)
                *out = old[side][u] - val;
            else if ((op & 0xffc) == 0x978) {
                unsigned t = old[side][u];
                *out = t >= val ? ((t - val) << 1) | 1 : t << 1;
            } else if ((op & 0xffc) == 0xdf8 || (op & 0xffc) == 0x2e0)
                *out = old[side][u] ^ val;
            else if ((op & 0xffc) == 0x2a0 || (op & 0xffc) == 0xdd8)
                *out = val ^ sext(u, 5);
            else if ((op & 0xffc) == 0x8c0)
                *out = old[side][src] - old[side][u];
            else if ((op & 0xffc) == 0x7f8 && !(dst & 1)) {
                uint64_t sub = (uint64_t)old[side ^ (word >> 12 & 1)][u] - old[side][src];
                *out = sub;
                out[1] = (sub >> 32) & 255;
            } else if ((op & 0xfc) == 0x48)
                *out = (int32_t)(old[side][src] << u) >> (word >> 8 & 31);
            else if ((op & 0xffc) == 0x8f8)
                *out = (int32_t)old[side][u] > (int32_t)val;
            else if ((op & 0xffc) == 0x578 && !(dst & 1)) {
                uint64_t sum = (uint64_t)old[side][u] + val;
                *out = sum;
                out[1] = sum >> 32;
            } else if ((op & 0xffc) == 0x5f8 && !(dst & 1)) {
                uint64_t sub = (uint64_t)old[side][u] - val;
                *out = sub;
                out[1] = (sub >> 32) & 255;
            } else if ((op & 0xfc) == 8)
                *out = (old[side][src] << (word >> 13 & 31)) >> (word >> 8 & 31);
            else if ((op & 0x7c) == 0x50)
                *out = old[side][dst] + (int16_t)imm;
            else if ((op & 0x7c) == 0x10 && d->queued < 6) {
                unsigned branch = base + sext(word >> 7, 21) * 4;
                dsp_branch(d, branch);
            } else if ((op & 0x3effc) == 0x360 && d->queued < 6) {
                dsp_branch(d, val);
            } else if (op == 0x001800e2 && !d->delay) {
                d->target = cr[6];
                d->delay = 6;
                cr[1] = (cr[1] & ~1u) | ((cr[1] >> 1) & 1);
            } else if ((op & 0xffc) == 0x360 && d->queued < 6) {
                dsp_branch(d, val);
                cycles += u & 7;
            } else if ((op & 0x1ffc) == 0x120 && d->queued < 6) {
                unsigned branch = base + sext(word >> 16, 12) * (h ? 2 : 4);
                dsp_branch(d, branch);
                cycles += u & 7;
            } else if ((op & 0x1ffc) == 0x160) {
                *out = base + sext(word >> 16, 7) * 4;
                cycles += u & 7;
            } else if ((op & ~0x1e000u) == 0 && u < 9)
                cycles += u;
            else if ((op & 0x007fffff) == 0x3e000 && !d->loop) {
                loop_start = 1;
                d->condition = pred;
                d->polling = (op >> 23) + 1;
                d->repeated = 0;
            } else if (((op & 0xfc03fffc) == 0x30000) && d->polling)
                skip = d->repeated ? (op >> 18) & 255 : 0;
            else if ((op & 0xfc03fffc) == 0x30000 && d->loop)
                skip = d->remaining < cr[13] + d->deferred ? (op >> 18) & 255 : 0;
            else if (op == 0x00034000 && d->polling) {
                unsigned p = d->condition >> 1;
                if (p && (!!old[p <= 3][p <= 3   ? p - 1
                                        : p == 6 ? 0
                                                 : p - 3] != (d->condition & 1))) {
                    kernel = 2;
                    d->repeated = 1;
                } else {
                    d->polling = 0;
                    d->loop = 0;
                    d->mask = 0;
                }
            } else if (((op & 0x007fffff) == 0x3a000 && op != 0x3a000) && !d->loop) {
                loop_start = 3;
            } else if (op == 0x3a000 && !d->loop) {
                loop_start = 2;
            } else if ((op == 0x00838000 || op == 0x38000) && !d->loop &&
                       (cr[13] || d->delay == 1)) {
                loop_start = d->delay != 1;
                loop2 = loop_start && op == 0x00838000;
                d->remaining = cr[13];
            } else if (((op & 0x003ffffc) == 0x34000) && d->loop)
                kernel = 1;
            else if ((op & 0xffc) == 0xad8)
                *out = sext(u, 5) < (int32_t)val;
            else if ((op & 0x1ffc) == 0x1a40)
                *out = old[side][src] + 2 * old[side][u];
            else if ((op & 0xffc) == 0xdb0)
                *out = old[side][u] & ~val;
            else if ((op & 0xffc) == 0xd80)
                *out = (int16_t)old[side][u] * (uint16_t)val;
            else if ((op & 0xffc) == 0x9b0)
                *out = old[side][u] & val;
            else if ((op & 0xffc) == 0x8b0)
                *out = old[side][u] | val;
            else if ((op & 0xffc) == 0xf98)
                *out = old[side][u] & ~val;
            else if ((op & 0x3effc) == 0x958 || (op & 0x3effc) == 0x938 || (op & 0xffc) == 0xe00 ||
                     ((op & 0xffc) == 0xe38 || (op & 0xffc) == 0x2b8 || (op & 0xffc) == 0x238 ||
                      (op & 0xffc) == 0x218 || (op & 0xffc) == 0xe18)) {
                float z = (op & 0x3effc) == 0x958 ? (float)(int32_t)val : (float)val;
                if ((op & 0xffc) == 0xe00 ||
                    ((op & 0xffc) == 0xe38 || (op & 0xffc) == 0x2b8 || (op & 0xffc) == 0x238 ||
                     (op & 0xffc) == 0x218 || (op & 0xffc) == 0xe18)) {
                    float a, b;
                    unsigned x = (op & 0xffc) == 0x2b8;
                    memcpy(&a, &old[side ^ x][u], 4);
                    memcpy(&b, &old[x ? side : side ^ (word >> 12 & 1)][src], 4);
                    z = (op & 0xffc) == 0xe00                                   ? a * b
                        : (x || (op & 0xffc) == 0xe38 || (op & 0xffc) == 0x238) ? a - b
                                                                                : a + b;
                }
                unsigned k = 0;
                while (k < 24 && d->loads[k].when)
                    k++;
                if (k == 24)
                    goto memfail;
                d->active_loads |= 1u << k;
                d->loads[k].when = d->cycles + 4;
                d->loads[k].bank = side;
                d->loads[k].reg = dst;
                memcpy(&d->loads[k].value, &z, 4);
            } else if ((op & 0xffc) == 0xe60 || (op & 0xffc) == 0xea0 || (op & 0xffc) == 0xe20) {
                float a, b;
                memcpy(&a, &old[side][u], 4);
                memcpy(&b, &val, 4);
                *out = (op & 0xffc) == 0xe60 ? a > b : (op & 0xffc) == 0xea0 ? a < b : a == b;
            } else if ((op & 0xffc) == 0xbf0)
                *out = sext(u, 5) ^ val;
            else if ((op & 0x3effc) == 0x778 && !(dst & 1)) {
                // INTDPU converts the complete unsigned word to a register pair.
                double z = val;
                memcpy(out, &z, sizeof z);
            } else if ((op & 0x3effc) == 0xa0 && !(dst & 1)) {
                float f;
                memcpy(&f, &val, 4);
                double z = f;
                memcpy(out, &z, 8);
            } else if ((op & 0xffc) == 0x4f8 && !(dst & 1)) {
                uint64_t diff = (int64_t)(int32_t)old[side][u] - (int32_t)val;
                out[0] = diff;
                out[1] = (diff >> 32) & 255;
            } else if ((op & 0x3effc) == 0x178) {
                float f;
                memcpy(&f, &val, 4);
                *out = !(f < 2147483648.0f)  ? 0x7fffffffu
                       : f <= -2147483648.0f ? 0x80000000u
                                             : (uint32_t)(int32_t)f;
            } else if ((op & 0x3effc) == 0xf60) {
                float f;
                memcpy(&f, &val, 4);
                f = 1.0f / f;
                memcpy(out, &f, 4);
            } else if (((op & 0xffc) == 0x5f0 || (op & 0xffc) == 0x338 || (op & 0xffc) == 0x5b0) &&
                       !(dst & 1)) {
                unsigned f = op & 0xffc, x = side ^ (word >> 12 & 1);
                float a, b;
                double l, t, z;
                memcpy(&a, &old[f == 0x5b0 ? x : side][u], 4);
                memcpy(&b, &val, 4);
                l = a;
                t = b;
                if (f == 0x338)
                    memcpy(&l, &old[side][u & 30], 8);
                if (f != 0x5f0)
                    memcpy(&t, &old[side][src & 30], 8);
                z = f == 0x338 ? l - t : l * t;
                memcpy(out, &z, 8);
            } else if (((op & 0xffc) == 0xe78 || (op & 0xffc) == 0xef8 || (op & 0xffc) == 0xe58 ||
                        (op & 0xffc) == 0x318 || (op & 0xffc) == 0x3b8 || (op & 0xffc) == 0x700) &&
                       !(dst & 1)) {
                int x = side ^ (word >> 12 & 1);
                double l, t, z;
                int sub = (op & 0xffc) == 0x3b8 || (op & 0xffc) == 0xe78;
                memcpy(&l, &old[sub ? x : side][u & 30], 8);
                memcpy(&t, &old[sub ? side : x][src & 30], 8);
                z = sub                     ? l - t
                    : (op & 0xffc) == 0xef8 ? t - l
                    : (op & 0xffc) == 0x700 ? l * t
                                            : l + t;
                for (unsigned j = 0; j < 2; j++) {
                    unsigned k = 0;
                    while (k < 24 && d->loads[k].when)
                        k++;
                    if (k == 24)
                        goto memfail;
                    d->active_loads |= 1u << k;
                    d->loads[k].when = d->cycles + ((op & 0xffc) == 0x700 ? 10 : 7);
                    d->loads[k].bank = side;
                    d->loads[k].reg = dst + j;
                    memcpy(&d->loads[k].value, (char *)&z + j * 4, 4);
                }
            } else if ((op & 0xffc) == 0x138) {
                double z;
                memcpy(&z, &old[side][src & 30], 8);
                float f = z;
                memcpy(out, &f, 4);
            } else if ((op & 0xffc) == 0x940)
                *out = val + u;
            else if ((op & 0x1ffc) == 0x1ec0)
                *out = old[side][src] + 8 * u;
            else if ((op & 0x1ffc) == 0x1e40)
                *out = old[side][src] + 8 * old[side][u];
            else if ((op & 0x3fffc) == 0x3e0) {
                // MVC TSCL snapshots TSCH. Reading TSCH directly must
                // return the last snapshot even if TSCL just wrapped.
                if (src == 10) {
                    uint64_t tsc = d->tsc_start && d->cycles >= d->tsc_start
                                       ? d->cycles - d->tsc_start : 0;
                    cr[11] = tsc >> 32;
                    *out = (uint32_t)tsc;
                } else
                    *out = src == 16 ? base : cr[src];
            } else if ((op & 0xffc) == 0x9c0)
                *out = val - u;
            else if ((op & 0xffc) == 0x8d8)
                *out = sext(u, 5) > (int32_t)val;
            else if ((op & 0x7c1ffc) == 0x40)
                *out = sext(u, 5);
            else if (op == 0x020c5744) {
                unsigned addr = old[0][3];
                if (!dsp_mem(d, addr, 4, true, &old[0][4]) ||
                    !dsp_mem(d, addr + 4, 4, true, &old[0][5]))
                    goto memfail;
                r[0][3] = addr + 16;
            } else if ((op & 0xc) == 12) {
                unsigned kind = word >> 4 & 7, n = kind == 0 || kind == 4 || kind == 5 ? 2
                                                   : kind < 4                          ? 1
                                                                                       : 4;
                unsigned addr = old[1][14 + (word >> 7 & 1)] + ((word >> 8) & 32767) * n;
                if (kind == 3 || kind == 5 || kind == 7) {
                    if (!dsp_mem(d, addr, n, true, &old[side][dst]))
                        goto memfail;
                } else if (!dsp_load(d, addr, n, side, dst))
                    goto memfail;
                else if (h & 0x100000)
                    cycles = 5;
            } else if ((op & 0xc) == 4 && (op & 0x100)) {
                unsigned kind = word >> 4 & 7, bank = word >> 7 & 1, mode = word >> 9 & 15;
                unsigned bytes = kind == 3 || kind == 5 ? 4 : 8;
                // Indexed LDNW/STNW advance in words even at unaligned addresses.
                // Byte scaling truncates the task pointer in the Clock callback argument.
                unsigned addr = old[bank][src],
                         off = (mode & 4 ? old[bank][u] : u) *
                               (bytes == 8 && (kind == 7 || kind == 2) && !(dst & 1) ? 1 : bytes);
                unsigned next = mode & 1 ? addr + off : addr - off;
                if (mode & 8)
                    r[bank][src] = next;
                if ((mode & 10) != 10)
                    addr = next;
                unsigned reg = bytes == 8 ? dst & ~1u : dst;
                if (!dsp_transfer(d, addr, bytes, kind == 4 || kind == 7 || kind == 5, side, reg,
                                  &old[side][reg]))
                    goto memfail;
            } else if ((op & 0xc) == 4) {
                unsigned mode = word >> 9 & 15, bank = word >> 7 & 1, kind = word >> 4 & 7;

                unsigned n = kind == 0 || kind == 4 || kind == 5 ? 2 : kind <= 3 ? 1 : 4;
                unsigned offset = (mode & 4 ? old[bank][u] : u) * n;
                unsigned addr = old[bank][src], next = mode & 1 ? addr + offset : addr - offset;
                if (mode & 8)
                    r[bank][src] = next;
                if ((mode & 10) != 10)
                    addr = next;
                if (kind == 7 || kind == 3 || kind == 5) {
                    if (!dsp_mem(d, addr, n, true, &old[side][dst]))
                        goto memfail;
                } else if (!dsp_load(d, addr, n, side, dst))
                    goto memfail;
                else if (kind == 2 || kind == 4)
                    for (unsigned i = 0; i < 24; i++) {
                        if (d->loads[i].when == d->cycles + 5 && d->loads[i].bank == side &&
                            d->loads[i].reg == dst)
                            d->loads[i].value = sext(d->loads[i].value, n * 8);
                    }
            } else {
                d->stop = "unsupported opcode";
                break;
            }
        }
        d->issued++;
        if (budget)
            budget--;
        d->pc += small ? 2 : 4;
        if (cycles > clocks)
            clocks = cycles;
        if (!parallel) {
            if (loop_start) {
                d->deferred = loop_start == 3;
                if (loop_start == 3)
                    d->remaining = cr[13] + 1;
                if (loop_start == 2)
                    d->remaining = cr[13] + 4;
                d->loop = d->pc;
                loop_start = 0;
            }
            if (kernel) {
                if (kernel == 2 || --d->remaining)
                    d->pc = d->loop;
                else {
                    d->loop = 0;
                    d->mask = 0;
                    cr[13] = 0;
                }
                kernel = 0;
            }
            if (link) {
                r[link - 1][3] = (h && (d->pc & 31) == 28) ? d->pc + 4 : d->pc;
                link = 0;
            }
            d->cycles += clocks;
            // Guest clock calibration uses 600 MHz DSP and 20 MHz Timer3.
            d->phase += clocks;
            if (d->phase >= 30) {
                dsp_timer_advance(d, 1);
                d->phase -= 30;
            }
            // Retire in the original slot order, including same-cycle writes
            // to a shared register. Most packets have no outstanding loads.
            for (unsigned mask = d->active_loads; mask; mask &= mask - 1) {
                unsigned i = __builtin_ctz(mask);
                if (d->cycles >= d->loads[i].when) {
                    r[d->loads[i].bank][d->loads[i].reg] = d->loads[i].value;
                    d->loads[i].when = 0;
                    d->active_loads &= ~(1u << i);
                }
            }
            if (d->delay) {
                if (clocks >= d->delay) {
                    d->pc = d->target;
                    if (d->suspended_count)
                        dsp_resume_poll(d);
                    d->delay = 0;
                    if (d->queued) {
                        d->target = d->pending_target[0];
                        d->delay = d->pending_delay[0];
                        d->queued--;
                        memmove(d->pending_target, d->pending_target + 1,
                                d->queued * sizeof(unsigned));
                        memmove(d->pending_delay, d->pending_delay + 1,
                                d->queued * sizeof(unsigned));
                    }
                }
                if (d->delay)
                    d->delay = d->delay > clocks ? d->delay - clocks : 1;
                for (unsigned j = 0; j < d->queued; j++)
                    d->pending_delay[j] -= clocks;
            }
            if (loop2) {
                loop2 = false;
                unsigned used = dsp_reduce_loop2(d);
                budget = budget > used ? budget - used : 0;
            }
            if (loop8) {
                loop8 = false;
                if (d->loop == d->pc) {
                    unsigned used = dsp_loop8(d);
                    budget = budget > used ? budget - used : 0;
                }
            }
        }
        continue;
    memfail:
        d->stop = "memory access";
    }
    if (d->stop && !strcmp(d->stop, "memory access"))
        fprintf(stderr, "C674x memory fault address=%08x A12=%08x B3=%08x\n", d->last_addr,
                r[0][12], r[1][3]);
    if (d->stop)
        fprintf(
            stderr,
            "C674x stop=%s pc=%08x instructions=%llu B15=%08x B14=%08x IER=%x CSR=%x compact=%llu "
            "word=%08x IRQ=%u RX=%u TX=%u\n",
            d->stop, d->pc, d->issued, r[1][15], r[1][14], cr[4], cr[1], d->compact, word,
            d->interrupts, d->received, d->sent);
}
static void dsp_boot(uint8_t *ddr) {
    dsp = (Dsp){.pc = 0x80c00000, .ddr = ddr};
    memset(dsp.masks, 0xff, sizeof dsp.masks);
    dsp_run(&dsp, 4096);
}
// HD packing can keep the DSP runnable while a simultaneous AM/FM
// request waits in its mailbox. After three busy ticks, let it execute
// up to the usual four-frame budget. Never credit unexecuted cycles.
enum { DSP_STREAM_CYCLES = 4 * DSP_SAMPLE_CYCLES, DSP_BURST_AFTER = 3 };
static inline bool dsp_stream_slice(const Dsp *d, unsigned slices, uint64_t elapsed) {
    if (!d->edma_enabled || !d->audio_enable || d->task == 0x81170f58)
        return false;
    if (d->busy_ticks >= DSP_BURST_AFTER)
        return slices < 24 && elapsed < DSP_STREAM_CYCLES;
    return slices < 9 && elapsed < 19000;
}
// One J5 tick represents 1 ms. Under active EDMA the interpreter can
// retire much less than a millisecond of work before the next A8 pass.
// Limit idle catch-up to four sample frames. Never truncate executed cycles.
static inline void dsp_finish_tick(Dsp *d, uint64_t start) {
    bool streaming = d->edma_enabled && d->audio_enable;
    bool idle = d->task == 0x81170f58;
    // Use one time base for TSCL, Timer3 and the 48 kHz sample clock.
    // While streaming, busy work consumes only the cycles it executes.
    // Idle catch-up is bounded to four frames to preserve phase alignment.
    if (!streaming || idle)
        d->busy_ticks = 0;
    else if (d->busy_ticks < DSP_BURST_AFTER)
        d->busy_ticks++;
    unsigned limit = streaming ? (idle ? DSP_STREAM_CYCLES : 0) : 600000;
    if (d->stop || !(d->cr[4] & 0x4000) || d->cycles - start >= limit)
        return;
    // AudioAmpOut has one millisecond to refill the alternate CH8 set.
    // The scheduler can still name the idle task while servicing an IRQ.
    // Stop at the first enabled source instead of charging the unexecuted
    // remainder of the slice against the new buffer. Leave dispatch, CSR
    // masking and acknowledgement to the ordinary interrupt path.
    uint64_t resume = d->cycles;
    while (d->cycles - start < limit) {
        unsigned delta = limit - (d->cycles - start);
        if (streaming && d->advance_audio) {
            d->advance_audio(d->cycles);
            if (d->cr[2] & d->cr[4] & 0xfff0)
                break;
            unsigned sample = DSP_SAMPLE_CYCLES - d->cycles % DSP_SAMPLE_CYCLES;
            if (sample < delta)
                delta = sample;
            if ((d->timer[14] & 1) && (d->timer[11] & 2)) {
                uint64_t timer = ((1ull << 32) - d->timer[15]) * 30 - d->phase;
                if (timer < delta)
                    delta = timer;
            }
        }
        dsp_timer_advance(d, (delta + d->phase) / 30);
        d->phase = (delta + d->phase) % 30;
        d->cycles += delta;
    }
    // Suspended pipeline writes retain their remaining latency.
    for (unsigned i = 0; i < 24; i++)
        if (d->loads[i].when)
            d->loads[i].when += d->cycles - resume;
}
static inline void dsp_tick(void) {
    uint64_t start = dsp.cycles;
    // A PaRAM read inside a DINT loop must still observe real CCNT and
    // TSCL values. Nine ordinary slices stretched two 20 ms startup waits
    // to about 145 A8 ticks. Allow up to one 600 MHz millisecond of real
    // masked polling, backing off as soon as the guest leaves the loop.
    for (unsigned slice = 0; slice < 40; slice++) {
        dsp.audio_poll = false;
        dsp_run(&dsp, 8192);
        if (dsp.stop || !dsp.audio_enable)
            break;
        uint64_t elapsed = dsp.cycles - start;
        // A fixed instruction count under-serves the multi-issue filters.
        if (dsp_stream_slice(&dsp, slice + 1, elapsed))
            continue;
        if (!dsp.audio_poll || (dsp.cr[1] & 1) || (slice >= 8 && !dsp.edma_enabled))
            break;
        // A full slice of this poll costs 18842 clocks. Leave enough
        // headroom for the last indivisible execute packet.
        if (elapsed >= 580000)
            break;
    }
    dsp_finish_tick(&dsp, start);
}
