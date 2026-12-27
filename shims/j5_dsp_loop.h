// SPRUFE8B §§7.5–7.9. Pipelined SPLOOPD 8 with a 22-cycle body,
// SPKERNEL 0,1, and a simple move/NOP epilogue. A decoded body overlaps
// the following iteration at an eight-cycle initiation interval.
enum DspLoopKind { DL_MV, DL_MVD, DL_ADD, DL_MUL, DL_LDW, DL_STW };
typedef struct {
    unsigned char kind, unit, dst, a, b, compact;
} DspLoopOp;
typedef struct {
    DspLoopOp op[8];
    unsigned n, once;
} DspPacket;
typedef struct {
    DspPacket issue[36];
    unsigned end;
} DspLoop;
static bool dsp_decode_loop8(Dsp *d, DspLoop *p) {
    // Decode the complete body and drain before touching architectural
    // state. Unknown shapes stay in the instruction interpreter.
    unsigned pc = d->pc, at = 0, step = 1;
    bool kernel = false, post = false;
    while (at < 36) {
        unsigned h, w = 0, base = pc & ~31u, index = (pc & 31) / 4;
        if (pc < 0x80c00000 || pc >= 0x81460000 || pc - d->pc >= 512 || (pc & 1))
            return false;
        uint8_t *packet = d->ddr + (base - 0x80000000);
        memcpy(&h, packet + 28, 4);
        if (h >> 28 != 14)
            h = 0;
        if (h && index == 7) {
            pc += 4;
            continue;
        }
        bool small = h >> (21 + index) & 1;
        if (!small && (pc & 2))
            return false;
        memcpy(&w, packet + (pc & 31), small ? 2 : 4);
        bool more = small ? h >> ((pc & 31) / 2) & 1 : w & 1;
        pc += small ? 2 : 4;
        DspPacket *g = p->issue + at;
        DspLoopOp op = {.compact = small};
        bool keep = true;
        if (small) {
            unsigned s = w & 1, x = s ^ (w >> 12 & 1), hi = h >> 15 & 16, ext = w >> 7 & 24;
            // SPMASK and the three compact MV units (appendix G).
            if ((w & 0x3c7e) == 0x2c66 && !post) {
                g->once = (w & 1) | ((w >> 6) & 14) | ((w >> 10) & 48);
                keep = false;
            } else if ((w & 0x1fff) == 0xc6e) {
                step = (w >> 13) + 1;
                keep = false;
            } else if ((w & 0x26) == 6 && (w & 24) != 24) {
                op.unit = (w >> 2 & 6) + s;
                op.dst = 32 * s + (w >> 13) + ((w & 64) ? ext : hi);
                op.a = 32 * x + (w >> 7 & 7) + ((w & 64) ? hi : ext);
            } else
                return false;
        } else {
            unsigned s = w >> 1 & 1, x = s ^ (w >> 12 & 1), f = w & 0xffc, u = w >> 13 & 31,
                     v = w >> 18 & 31;
            op.dst = 32 * s + (w >> 23 & 31);
            op.a = 32 * x + v;
            if (w >> 28)
                return false;
            if ((w & ~1u) == 0x00434000 && !post && at == 21) {
                // SPKERNEL 0,1 resumes fetch one cycle into drain.
                kernel = true;
                keep = false;
            } else if ((w & 0xfc03fffc) == 0x30000 && !post) {
                g->once = w >> 18 & 255;
                keep = false;
            } else if ((w & ~0x1e000u) == 0 && u < 9) {
                step = u + 1;
                keep = false;
            } else if ((f == 0x6a0 || f == 0xfd8 || f == 0x8f0) && u == 0) {
                op.unit = s + (f == 0x6a0 ? 2 : f == 0x8f0 ? 4 : 0);
            } else if ((w & 0x3effc) == 0x340f0) {
                op.kind = DL_MVD;
                op.unit = 6 + s;
            } else if (f == 0xe00 || f == 0xe18 || f == 0x218) {
                op.kind = f == 0xe00 ? DL_MUL : DL_ADD;
                op.unit = s + (f == 0xe00 ? 6 : f == 0xe18 ? 2 : 0);
                op.b = 32 * s + u;
            } else if ((w & 0x3ff7c) == 0x3664 || (w & 0x3ff7c) == 0x3674) {
                // Only aligned LDW/STW with postincrement by one word.
                if (h & 0x100000)
                    return false;
                op.kind = w & 16 ? DL_STW : DL_LDW;
                op.unit = 4 + (w >> 7 & 1);
                op.a = 32 * (w >> 7 & 1) + v;
            } else
                return false;
        }
        if (keep) {
            if (g->n >= 8 || (post && op.kind != DL_MV))
                return false;
            g->op[g->n++] = op;
        }
        if (!more) {
            at += step;
            step = 1;
            if (kernel) {
                if (at != 22)
                    return false;
                kernel = false;
                post = true;
                at = 23;
            }
            if (post && at > 36)
                return false;
            if (!post && at > 21)
                return false;
        }
    }
    if (!post || at != 36)
        return false;
    p->end = pc;
    return true;
}
static inline bool dsp_overlap(DspPacket *dst, DspPacket *src, unsigned mask) {
    for (unsigned i = 0; i < src->n; i++) {
        DspLoopOp op = src->op[i];
        if (mask >> op.unit & 1)
            continue;
        if (dst->n == 8 || (dst->once >> op.unit & 1))
            return false;
        dst->once |= 1u << op.unit;
        dst->op[dst->n++] = op;
    }
    return true;
}
static bool dsp_schedule_loop8(DspLoop *p, DspPacket *plan) {
    // The first three iterations overlap while the loop buffer loads.
    // Rows 24..31 then repeat for each full stage. In the last 14
    // cycles the previous two iterations overlap the post-loop code.
    // SPMASK on a fetch suppresses the same units coming from the buffer
    // and keeps the masked operations out of subsequent iterations.
    for (int c = 0; c < 46; c++) {
        int post = c >= 33 ? c - 33 + 23 : 0;
        if (post && !dsp_overlap(plan + c, p->issue + post, 0))
            return false;
        for (int i = 0; i <= 3; i++) {
            int phase = c - 8 * i;
            if (phase < 0 || phase >= 22)
                continue;
            DspPacket *q = p->issue + phase;
            unsigned skip = i ? q->once | (c < 22 ? p->issue[c].once : 0) : 0;
            if (!dsp_overlap(plan + c, q, skip))
                return false;
        }
    }
    return true;
}
static unsigned dsp_loop8(Dsp *d) {
    DspLoop decoded = {0};
    DspPacket plan[46] = {0};
    unsigned n = d->remaining;
    if (n < 4 || n > 512 || d->delay || !d->edma_enabled || !dsp_decode_loop8(d, &decoded) ||
        !dsp_schedule_loop8(&decoded, plan))
        return 0;
    // Like the existing counted-loop interpreter, leave interrupts
    // latched through SPKERNEL. At most 512 * 8 + 14 clocks per call.
    // Accept pending LDW/MVD/FP results from the prologue.
    struct Out {
        unsigned char dest;
        uint32_t value;
    };
    struct Queue {
        unsigned n;
        struct Out out[40];
    } queue[8] = {0};
    for (unsigned m = d->active_loads; m; m &= m - 1) {
        int k = __builtin_ctz(m);
        unsigned rel = d->loads[k].when - d->cycles;
        if (!rel || rel > 5)
            return 0;
        queue[rel].out[queue[rel].n++] =
            (struct Out){d->loads[k].bank * 32 + d->loads[k].reg, d->loads[k].value};
    }
    memset(d->loads, 0, sizeof d->loads);
    d->active_loads = 0;
    unsigned issued = 0, compact = 0;
    uint32_t regs[64];
    memcpy(regs, d->r, sizeof regs);
    unsigned count = n * 8 + 14;
    // All reads see the packet's original registers. Moves and pointer
    // increments retire after one cycle, ADDSP/MPYSP/MVD after four,
    // and loads after five. A ring bin fits 24 incoming results plus
    // the eight units and delayed results from previous cycles.
    for (unsigned i = 0; i < count; i++) {
        unsigned row = i < 24 ? i : i < n * 8 ? 24 + (i & 7) : i - n * 8 + 32;
        DspPacket *q = plan + row;
        issued += q->n;
        for (unsigned j = 0; j < q->n; j++) {
            DspLoopOp op = q->op[j];
            unsigned val = regs[op.a], latency = 1;
            compact += op.compact;
            if (op.kind == DL_MUL || op.kind == DL_ADD) {
                float a, b, z;
                memcpy(&a, &val, 4);
                memcpy(&b, regs + op.b, 4);
                z = op.kind == DL_MUL ? a * b : a + b;
                memcpy(&val, &z, 4);
                latency = 4;
            } else if (op.kind == DL_LDW || op.kind == DL_STW) {
                unsigned addr = val;
                uint8_t *data = dsp_pointer(d, addr, 4);
                d->last_addr = addr;
                if (!data || (addr & 3)) {
                    d->stop = "memory access";
                    return 0;
                }
                struct Queue *next = queue + ((i + 1) & 7);
                next->out[next->n++] = (struct Out){op.a, addr + 4};
                if (op.kind == DL_STW) {
                    memcpy(data, regs + op.dst, 4);
                    continue;
                }
                memcpy(&val, data, 4);
                latency = 5;
            } else if (op.kind == DL_MVD)
                latency = 4;
            struct Queue *next = queue + ((i + latency) & 7);
            next->out[next->n++] = (struct Out){op.dst, val};
        }
        struct Queue *now = queue + ((i + 1) & 7);
        for (unsigned j = 0; j < now->n; j++)
            regs[now->out[j].dest] = now->out[j].value;
        now->n = 0;
    }
    memcpy(d->r, regs, sizeof regs);
    d->cycles += count;
    dsp_timer_advance(d, (d->phase + count) / 30);
    d->phase = (d->phase + count) % 30;
    for (unsigned i = 1; i <= 4; i++) {
        struct Queue *now = queue + ((count + i) & 7);
        for (unsigned j = 0; j < now->n; j++) {
            // Preserve the drain's last delayed writes for scalar code.
            unsigned k = __builtin_ctz(~d->active_loads);
            if (k >= 24) {
                d->stop = "kernel pipeline";
                return 0;
            }
            d->active_loads |= 1u << k;
            d->loads[k].when = d->cycles + i;
            d->loads[k].bank = now->out[j].dest / 32;
            d->loads[k].reg = now->out[j].dest & 31;
            d->loads[k].value = now->out[j].value;
        }
    }
    d->pc = decoded.end;
    ++d->loop8_runs;
    d->remaining = d->loop = d->mask = d->cr[13] = 0;
    d->issued += issued;
    d->compact += compact;
    return issued;
}

// Compact II=2 bit-reduction loop (SPRUFE8B, section 7). Decode both
// fetch packets, including their parallel bits and epilogue. Only the
// aligned, straight-line RAM form is safe to fuse. A different body or
// any outstanding register/branch delay stays on the scalar path.
static unsigned dsp_reduce_loop2(Dsp *d) {
    unsigned n = d->remaining;
    if (!d->edma_enabled || (d->pc & 31) != 20 || d->loop != d->pc ||
        d->queued || d->delay || d->active_loads || d->polling ||
        n < 5 || n > 32 || n != d->cr[13])
        return 0;
    uint8_t *p = dsp_pointer(d, d->pc - 20, 64);
    if (!p)
        return 0;
    uint32_t h, next;
    uint16_t w[16];
    memcpy(&h, p + 28, 4);
    memcpy(&next, p + 60, 4);
    memcpy(w, p + 20, sizeof w);
    // First packet ends with LDW *Ap++,A0 / NOP 3 / SPMASK L1 || MV As,A2.
    if ((h & 0xfffcfc00u) != 0xec001000u || (next & 0xffff07ffu) != 0xe7600044u ||
        (w[0] & ~0x180u) != 0x0c0c || w[1] != 0x4c6e ||
        w[2] != 0x2c67 || (w[3] & ~0x380u) != 0x4046)
        return 0;
    unsigned ptr = 4 + ((w[0] >> 7) & 3), src = (w[3] >> 7) & 7;
    // AND / CMPEQ / SPMASK L2 || MVK 0,B0 / XOR 1,A1,B1 /
    // SPKERNEL 0,0 || XOR B1,B0,B0 / MV A2,As / NOP 7.
    if (src < 3 || ptr == src || w[6] != 0x4408 || w[7] != 0x0826 ||
        w[8] != 0x2ce6 || w[9] != 0x0427 || w[10] != 0x3dda || w[11] != 0x0084 ||
        w[12] != 0x1c66 || w[13] != 0x2449 || w[14] != (src << 13 | 0x014e) ||
        w[15] != 0xcc6e)
        return 0;
    uint32_t *a = d->r[0], *b = d->r[1], addr = a[ptr];
    uint8_t *data = dsp_pointer(d, addr, n * 4);
    if (!data || (addr & 3))
        return 0;
    // Each LDW retires five clocks later. Its AND, CMPEQ and two
    // XORs consume the result before the next load overwrites A0.
    // Both masked initializers run once. The drain overlaps MV/NOP.
    uint32_t last = 0, bit = 0;
    for (unsigned i = 0; i < n; i++) {
        memcpy(&last, data + i * 4, 4);
        last &= a[src];
        bit ^= last != 0;
    }
    a[ptr] += n * 4;
    d->last_addr = a[ptr] - 4;
    a[0] = last;
    a[1] = last == 0;
    a[2] = a[src];
    b[0] = bit;
    b[1] = last != 0;
    unsigned clocks = 2 * n + 8, issued = 6 * n + 7;
    d->cycles += clocks;
    dsp_timer_advance(d, (d->phase + clocks) / 30);
    d->phase = (d->phase + clocks) % 30;
    d->pc += 32;
    d->remaining = d->loop = d->mask = d->cr[13] = 0;
    d->issued += issued;
    d->compact += issued - n;
    ++d->loop2_runs;
    return issued;
}
