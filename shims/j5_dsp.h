// Offline C674x interpreter for the stock J5 boot stream. TI SPRUFE8B.
// Keep the decoded machine state at unsupported instructions for inspection.
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stdbool.h>

typedef struct {
    uint32_t r[2][32], cr[32], pc, target, delay, pending_target[6], pending_delay[6],
        queued;
    uint64_t cycles; // Keep pending writes distinct from the empty slot across TSCL wrap.
    unsigned last_addr, condition, repeated, polling, phase, timer[24], timer_level, mar[256],
        cache[3], mux[3], flags[4], masks[4], mail_level, sgie, loop, deferred, remaining, mask,
        issued, compact, interrupts, received, sent;
    struct {
        uint64_t when;
        unsigned bank, reg, value;
    } loads[24]; // Two parallel doubleword loads per cycle plus arithmetic results
    uint32_t pad[3], mmu[24], tlb[32], tlb_valid, cache_base, task, switches, reserved;
    bool allow_reserved;
    uint8_t *ddr;
    const char *stop;
} Dsp;
static Dsp dsp;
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
        (addr == 0x01845028 || addr == 0x01844004 || addr == 0x01844010 || addr == 0x01844014)) {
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
static inline bool dsp_interrupt(Dsp *d, unsigned lines) {
    d->cr[2] |= lines & 0xfff0;
    unsigned pending = d->cr[2] & d->cr[4] & 0xfff0;
    if (!pending || !(d->cr[1] & 1) || !(d->cr[4] & 2) || d->delay || d->stop)
        return false;
    // Drain pending writes before the vector uses the interrupted registers.
    for (unsigned i = 0; i < 24; i++)
        if (d->loads[i].when) {
            d->r[d->loads[i].bank][d->loads[i].reg] = d->loads[i].value;
            d->loads[i].when = 0;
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
        d->loads[k].when = d->cycles + 5;
        d->loads[k].bank = bank;
        d->loads[k].reg = reg + i;
        memcpy(&d->loads[k].value, ptr + 4 * i, 4);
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
    if (small && (w & 0x47e) == 0x42e)
        return 2 + (w & 1);
    if (small) {
        if (w == 0x3d85 || w == 0x3d05 || (w & 0x8c05) == 0x8c05 || (w & 0x47e) == 0x436 ||
            (w & 0x7e) == 0x76)
            return 4 + (w & 1);
        if ((w & 0x7e) == 0x2e || (w & 0x7e) == 0x4e || (w & 0x7e) == 0x6e || (w & 0x1e) == 0x12)
            return 2 + (w & 1);
        if ((w & 0x40e) == 0x400 || (w & 0x40e) == 0 || (w & 0x66) == 6 || (w & 0x66) == 0x46 ||
            (w & 0x7e) == 0x26 || w == 0x76c1)
            return w & 1;
    } else {
        if ((w & 0xc) == 4)
            return 4 + ((w >> 7) & 1);
        if ((w & 0x1c) == 0x18)
            return (w >> 1) & 1;
        if ((w & 0x7c) == 0x40)
            return 4 + ((w >> 1) & 1);
        if ((w & 0x7c) == 0x50 || (w & 0x7c) == 0x20 || (w & 0x3c) == 0x28 || (w & 0x7c) == 0x48)
            return 2 + ((w >> 1) & 1);
    }
    return -1;
}
static void dsp_run(Dsp *d, unsigned budget) {
    uint32_t (*r)[32] = d->r, *cr = d->cr;
    uint32_t old[2][32], word = 0;
    unsigned skip = 0, clocks = 1, parallel = 0, link = 0, kernel = 0, loop_start = 0;
    while (!d->stop && (budget || parallel)) {
        unsigned pc = d->pc, base = pc & ~31u, slot = (pc & 31) / 4;
        if (pc < 0x80c00000 || pc >= 0x81460000 || (pc & 1)) {
            d->stop = "fetch range";
            break;
        }
        unsigned h;
        memcpy(&h, d->ddr + (base - 0x80000000) + 28, 4);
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
            dsp_interrupt(d, 0);
            if (pc != d->pc)
                continue;
            memcpy(old, r, sizeof old);
            clocks = 1;
            skip = 0;
        }
        word = 0;
        memcpy(&word, d->ddr + (pc - 0x80000000), small ? 2 : 4);
        unsigned cycles = 1;
        parallel = small ? (h >> ((pc & 31) / 2)) & 1 : word & 1;
        int unit = skip ? dsp_mask_unit(word, small) : 0;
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
            if ((word & 0x60e) == 0x204 && !(h & 0x60000)) {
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
            else if ((word == 0x0ee7 || word == 0xde7 || word == 0xc67) && !d->loop) {
                loop_start = 3;
            } else if ((word == 0xdaef || word == 0xda6f || word == 0xdb6f) && loop_start == 3)
                cr[13] = old[1][b];
            else if (word == 0x1d45) {
                if (!dsp_mem(d, old[1][6], 4, true, &old[1][4]))
                    goto memfail;
                r[1][6] += 4;
            } else if ((word == 0x1ce6 || word == 0x1c66) && d->loop && !d->polling) {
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
            } else if (word == 0x1ec5) {
                if (!dsp_mem(d, old[1][5], 1, true, &old[1][4]))
                    goto memfail;
                r[1][5]++;
            } else if (word == 0x8263)
                r[1][4] = (int16_t)old[1][4];
            else if (word == 0x40b7)
                r[1][2] = old[1][2] + old[1][1];
            else if ((word & 0x1c0e) == 0xc0a && !(h & 0x8000))
                r[s][c + hi] = (int32_t)old[s][b + hi] >> a;
            else if ((word & 0x47e) == 0x442)
                r[s][b + hi] = old[s][b + hi] >> (a | ((word >> 8) & 24));
            else if (word == 0xa3b7)
                r[1][5] = old[1][5] + old[1][7];
            else if (word == 0xe483)
                r[1][1] = old[1][1] << 7;
            else if (word == 0x2cc3)
                r[1][1] = old[1][1] >> 9;
            else if (word == 0x85e2) {
                unsigned sh = old[0][4] & 63;
                r[0][3] = sh < 32 ? old[0][3] << sh : 0;
            } else if (word == 0x6602)
                r[0][4] = old[0][4] << 3;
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
            } else if (word == 0x0663) {
                unsigned sh = old[1][0] & 63;
                r[1][4] = sh < 32 ? old[1][4] << sh : 0;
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
            } else if (word == 0xde33)
                r[1][4] = 190;
            else if ((word & 0x147e) == 0x26)
                r[s][word >> 11 & 1] = a == old[s][b + hi];
            else if ((word & 0x747e) == 0x1026)
                r[s][word >> 11 & 1] = (int32_t)old[s][b + hi] > 0;
            else if ((word & 0x1e) == 0x12)
                r[s][b + hi] = a | ((word >> 8) & 24) | (word & 96) | ((word >> 3) & 128);
            else if ((word & 0xe0e) == 0x604 && !(h & 0x60000)) {
                if (!dsp_mem(d, old[s][4 + (b & 3)] + old[s][a + hi], 1, true,
                             &old[word >> 12 & 1][c + hi]))
                    goto memfail;
            } else if ((word & 0xe0e) == 0x404 && !(h & 0x40000)) {
                if (!dsp_mem(d, old[s][4 + (b & 3)] + 4 * old[s][a + hi], 4, true,
                             &old[word >> 12 & 1][c + hi]))
                    goto memfail;
            } else if ((word & 0xe0e) == 0x40c && !(h & 0x40000)) {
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
            else if ((word & 0x1c7f) == 0x6f && d->queued < 6) {
                dsp_branch(d, old[1][b + hi]);
                cycles += a;
            } else if ((word & 0x47e) == 0x22)
                r[s][b + hi] = old[s][b + hi] | (1u << (((word >> 8) & 24) + a));
            else if (word == 0x0de4) {
                if (!dsp_mem(d, old[0][7], 4, true, &old[0][6]))
                    goto memfail;
                r[0][7] += 4;
            } else if (word == 0x2442)
                r[s][hi] = old[s][hi] >> 1;
            else if (word == 0x1836)
                r[0][0] = old[0][0] - old[1][0];
            else if (word == 0xc562)
                r[0][2] = old[0][6] < 32 ? old[0][2] << old[0][6] : 0;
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
            else if (word == 0x7982)
                r[0][0] = (old[0][3] >> 4) & 1;
            else if (word == 0xd182)
                r[0][0] = (old[0][3] >> 9) & 1;
            else if ((word & 0xc0e) == 0x40a && !(h & 0x8000))
                r[s][c + hi] = w << a;
            else if ((word & 0xfc66) == 0xf866)
                r[s][b + hi] = old[s][b + hi] ^ 1;
            else if (word == 0xd86f)
                cr[13] = old[1][0];
            else if (word == 0x0c66 && !d->loop && cr[13]) {
                loop_start = 1;
                d->remaining = cr[13];
            } else if ((word & 0x3c7e) == 0x2c66 && d->polling) {
                skip = d->repeated ? ((word & 1) | ((word >> 6) & 14) | ((word >> 10) & 48)) : 0;
            } else if ((word & 0x3c7e) == 0x2c66 && d->loop && (d->deferred || word == 0x2e66)) {
                skip = d->remaining < cr[13] + d->deferred
                           ? ((word & 1) | ((word >> 6) & 14) | ((word >> 10) & 48))
                           : 0;
            } else if (word == 0x2ce6 && d->loop) {
                d->mask = 1;
            } else if (word == 0x1c66 && d->polling) {
                if (old[d->condition][0]) {
                    kernel = 2;
                    d->repeated = 1;
                } else {
                    d->polling = 0;
                    d->loop = 0;
                    d->mask = 0;
                }
            } else if (word == 0x1c67 && d->loop) {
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
            if ((pred == 1 && (op & 0x7c) != 0x10 && op != 0x4000 && op != 0x6000 &&
                 (op & 0x7c) != 0x7c) ||
                pred >= 14) {
                d->stop = "predicate";
                break;
            }
            unsigned p = pred >> 1;
            if ((h & 0x100000) && (op & 0xc) == 4 && ((0x57 >> (word >> 4 & 7)) & 1))
                cycles = 5;
            if (pred == 1 && (op & 0x7c) == 0x7c)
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
                else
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
            } else if ((op & 0xffc) == 0x630 && !(dst & 1)) {
                uint64_t product = (uint64_t)old[side][u] * val;
                for (unsigned j = 0; j < 2; j++) {
                    unsigned k = 0;
                    while (k < 24 && d->loads[k].when)
                        k++;
                    if (k == 24)
                        goto memfail;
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
            else if ((op & 0x1ffc) == 0x1020 && !d->delay) {
                if ((int32_t)old[side][dst] >= 0) {
                    d->target = base + sext(word >> 13, 10) * 4;
                    d->delay = 6;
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
            else if ((op & 0x1ffc) == 0x1c40)
                *out = old[side][src] + 4 * old[side][u];
            else if ((op & 0xffc) == 0x398)
                *out = (old[side][u] & 0xffff0000) | (val & 65535);
            else if ((op & 0xffc) == 0xd58) {
                unsigned pattern = u & 1 ? val : ~val;
                *out = pattern ? __builtin_clz(pattern) : 32;
            } else if ((op & 0xffc) == 0xd70)
                *out = val - old[side][u];
            else if ((op & 0xffc) == 0xb30)
                *out = old[side][u] - val;
            else if ((op & 0xffc) == 0x978) {
                unsigned t = old[side][u];
                *out = t >= val ? ((t - val) << 1) | 1 : t << 1;
            } else if ((op & 0xffc) == 0xdf8)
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
            else if ((op & 0xffc) == 0x5f8 && !(dst & 1)) {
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
                d->condition = p <= 3;
                d->polling = (op >> 23) + 1;
                d->repeated = 0;
            } else if (((op & 0xfc03fffc) == 0x30000) && d->polling)
                skip = d->repeated ? (op >> 18) & 255 : 0;
            else if (op == 0x00034000 && d->polling) {
                if (old[d->condition][0]) {
                    kernel = 2;
                    d->repeated = 1;
                } else {
                    d->polling = 0;
                    d->loop = 0;
                    d->mask = 0;
                }
            } else if ((op == 0x0283a000 || op == 0x0503a000) && !d->loop) {
                loop_start = 3;
            } else if (op == 0x3a000 && !d->loop) {
                loop_start = 2;
            } else if ((op == 0x00838000 || op == 0x38000) && !d->loop &&
                       (cr[13] || d->delay == 1)) {
                loop_start = d->delay != 1;
                d->remaining = cr[13];
            } else if ((op == 0x00034000 || op == 0x08034000 || op == 0x00c34000 ||
                        op == 0x00434000 || op == 0x06034000) &&
                       d->loop)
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
            else if ((op & 0x3effc) == 0x938 || (op & 0xffc) == 0xe00 ||
                     ((op & 0xffc) == 0x238 || (op & 0xffc) == 0x218 || (op & 0xffc) == 0xe18)) {
                float z = (float)val;
                if ((op & 0xffc) == 0xe00 ||
                    ((op & 0xffc) == 0x238 || (op & 0xffc) == 0x218 || (op & 0xffc) == 0xe18)) {
                    float a, b;
                    memcpy(&a, &old[side][u], 4);
                    memcpy(&b, &val, 4);
                    z = (op & 0xffc) == 0xe00 ? a * b : (op & 0xffc) == 0x238 ? a - b : a + b;
                }
                unsigned k = 0;
                while (k < 24 && d->loads[k].when)
                    k++;
                if (k == 24)
                    goto memfail;
                d->loads[k].when = d->cycles + 4;
                d->loads[k].bank = side;
                d->loads[k].reg = dst;
                memcpy(&d->loads[k].value, &z, 4);
            } else if ((op & 0xffc) == 0xe60) {
                float a, b;
                memcpy(&a, &old[side][u], 4);
                memcpy(&b, &val, 4);
                *out = a > b;
            } else if ((op & 0xffc) == 0xbf0)
                *out = sext(u, 5) ^ val;
            else if ((op & 0x3effc) == 0xa0 && !(dst & 1)) {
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
            } else if (((op & 0xffc) == 0x3b8 || (op & 0xffc) == 0x700) && !(dst & 1)) {
                int x = side ^ (word >> 12 & 1);
                double l, t, z;
                int sub = (op & 0xffc) == 0x3b8;
                memcpy(&l, &old[sub ? x : side][u & 30], 8);
                memcpy(&t, &old[sub ? side : x][src & 30], 8);
                z = sub ? l - t : l * t;
                for (unsigned j = 0; j < 2; j++) {
                    unsigned k = 0;
                    while (k < 24 && d->loads[k].when)
                        k++;
                    if (k == 24)
                        goto memfail;
                    d->loads[k].when = d->cycles + (sub ? 7 : 10);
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
            else if ((op & 0x3fffc) == 0x3e0)
                *out = src == 10 ? (uint32_t)d->cycles : src == 16 ? base : cr[src];
            else if ((op & 0xffc) == 0x9c0)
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
                unsigned addr = old[bank][src], off = (mode & 4 ? old[bank][u] : u) * bytes;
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
            for (unsigned i = 0; i < 24; i++)
                if (d->loads[i].when && d->cycles >= d->loads[i].when) {
                    r[d->loads[i].bank][d->loads[i].reg] = d->loads[i].value;
                    d->loads[i].when = 0;
                }
            if (d->delay) {
                if (clocks >= d->delay) {
                    d->pc = d->target;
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
        }
        continue;
    memfail:
        d->stop = "memory access";
    }
    if (d->stop && !strcmp(d->stop, "memory access"))
        fprintf(stderr, "C674x memory fault address=%08x A12=%08x B3=%08x\n", d->last_addr,
                r[0][12], r[1][3]);
    if (d->stop)
        fprintf(stderr,
                "C674x stop=%s pc=%08x instructions=%u B15=%08x B14=%08x IER=%x CSR=%x compact=%u "
                "word=%08x IRQ=%u RX=%u TX=%u\n",
                d->stop, d->pc, d->issued, r[1][15], r[1][14], cr[4], cr[1], d->compact, word,
                d->interrupts, d->received, d->sent);
}
static void dsp_boot(uint8_t *ddr) {
    dsp = (Dsp){.pc = 0x80c00000, .ddr = ddr};
    memset(dsp.masks, 0xff, sizeof dsp.masks);
    dsp_run(&dsp, 4096);
}
// One J5 service tick is 1 ms. Charge the remaining virtual time to
// Timer3 and TSCL without retiring extra instructions or shortening the
// latency of partially executed packets. TSCL wraps every ~7.16 seconds.
static inline void dsp_tick(void) {
    uint64_t start = dsp.cycles;
    dsp_run(&dsp, 8192);
    if (!dsp.stop && (dsp.cr[4] & 0x4000) && dsp.cycles - start < 600000) {
        unsigned delta = 600000 - (dsp.cycles - start);
        dsp_timer_advance(&dsp, (delta + dsp.phase) / 30);
        dsp.phase = (delta + dsp.phase) % 30;
        for (unsigned i = 0; i < 24; i++)
            if (dsp.loads[i].when)
                dsp.loads[i].when += delta;
        dsp.cycles += delta;
    }
}
