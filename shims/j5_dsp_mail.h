// Stock P0478T PaRAM streams. An endpoint with end == 0 is a fixed
// peripheral port. Others are the observed half-open DDR buffer ranges.
// The final column limits chaining to the actual audio pipeline.
typedef struct {
    unsigned src, src_end, dst, dst_end, chain;
} DspAudioPath;
static const DspAudioPath dsp_paths[] = {
    [51] = {0x4a1b1000, 0, 0x8135b880, 0x8135c480, 0},
    [56] = {0x87b5ef80, 0x87b61f80, 0x4a1a5000, 0, 0},
    [57] = {0x4a1a5000, 0, 0x87b63800, 0x87b64484, 0},
    [8] = {0x81346300, 0x8134ab00, 0x46000000, 0, 0},
    [10] = {0x87b61f80, 0x87b637a0, 0x46400000, 0, 38},
    [11] = {0x46400000, 0, 0x8134ab00, 0x8134db00, 0},
    [13] = {0x46800000, 0, 0x87b61f80, 0x87b637a0, 37},
    [14] = {0x8130c080, 0x8130e480, 0x47000108, 0, 0},
    [15] = {0x47000100, 0, 0x81353b10, 0x81356b90, 0},
    [36] = {0x87b61f80, 0x87b637a0, 0x8134f300, 0x81352300, 0},
    [37] = {0x87b61f80, 0x87b637a0, 0x87b61f80, 0x87b637a0, 39},
    [38] = {0x81357800, 0x81359000, 0x87b61f80, 0x87b637a0, 0},
    [39] = {0x87b61f80, 0x87b637a0, 0x87b61f80, 0x87b637a0, 36},
};
// P0478T binds INT6 to 0x811b1b60. INTMUX selects event 20 for that vector.
static void dsp_audio_irq(void) {
    ++dsp.audio_irqs;
    dsp_event(&dsp, 20);
}
static bool dsp_audio_copy(unsigned ch, const DspAudioPath *path, unsigned p[8]) {
    unsigned len = p[2] & 65535, rows = p[2] >> 16;
    // AB sync. BIDX steps within a frame, CIDX from one frame start to the next.
    unsigned src = p[1], dst = p[3];
    for (unsigned i = 0; i < rows; i++) {
        if (path->dst_end &&
            (path->src_end ? (src < path->src || src > path->src_end - len) : src != path->src))
            return false;
        if (path->dst_end ? (dst < path->dst || dst > path->dst_end - len) : dst != path->dst)
            return false;
        if (path->dst_end) {
            if (path->src_end)
                memmove(physical + dst, physical + src, len);
            else
                memset(physical + dst, 0, len);
        }
        src += (int16_t)p[4];
        dst += (int16_t)(p[4] >> 16);
    }
    // CH57 is A-synchronized. One stereo frame consumes both requests.
    if (!(p[0] & 4)) {
        p[1] = src - (int16_t)p[4];
        p[3] = dst - (int16_t)(p[4] >> 16);
    }
    p[1] += (int16_t)p[6];
    p[3] += (int16_t)(p[6] >> 16);
    if (ch == 36)
        ++dsp.ch36_frames;
    return true;
}
static bool dsp_audio_frame(unsigned ch) {
    if (ch >= sizeof dsp_paths / sizeof *dsp_paths || !dsp_paths[ch].src)
        return false;
    const DspAudioPath *path = &dsp_paths[ch];
    uint8_t *param = physical + 0x49004000;
    unsigned p[8];
    memcpy(p, param + 32 * ch, sizeof p);
    unsigned len = p[2] & 65535, rows = p[2] >> 16, link = p[5] & 65535;
    unsigned max_rows = ch == 51 ? 32 : ch == 8 ? 24 : 2;
    if ((!(p[0] & 4) && ch != 57) || p[7] > 3072 || !rows || rows > max_rows ||
        (len != 2 && len != 4 && len != 8 && len != 16) || link > 0xfe0 || (link & 31) ||
        (path->chain && ((p[0] >> 12) & 63) != path->chain))
        return false;
    // SPRUGZ8G 8.3.3.4 and 8.3.5.3. A non-null set with zero CCNT
    // consumes one event but transfers no data. AudioAmpOut alternates
    // CCNT 0 and 96 in the two CH8 reload sets at 0x09004a40/0x09004a60.
    // Returning failure here stranded both output tasks on a late swap.
    if (!p[7]) {
        ++dsp.audio_dummy;
    } else {
        if (!dsp_audio_copy(ch, path, p))
            return false;
        --p[7];
    }
    bool end = !p[7];
    unsigned opt = p[0];
    if (!(opt & 8)) { // STATIC descriptors do not reload or advance.
        if (end)
            memcpy(p, param + link, sizeof p);
        memcpy(param + 32 * ch, p, sizeof p);
    }
    if (dsp.edma_enabled && (opt & (end ? 0x100000 : 0x200000))) {
        uint64_t bit = 1ull << ((opt >> 12) & 63);
        if (!(dsp.audio_ipr & bit) && (dsp.audio_ier & bit))
            dsp_audio_irq();
        dsp.audio_ipr |= bit;
    }
    if (path->chain && (opt & (end ? 0x400000 : 0x800000)))
        return dsp_audio_frame(path->chain);
    return true;
}
// 600 MHz TSCL / 48 kHz. Firmware aligns channels against one another
// while interrupts are masked. Sampling only at tick boundaries introduces
// a 48-frame skew for each consecutive wait on a new channel.
static void dsp_audio_advance(uint64_t cycle) {
    static const unsigned requests[58] = {[56] = 2, [57] = 1, [8] = 2,  [10] = 2,
                                          [11] = 2, [13] = 2, [14] = 3, [15] = 8};
    if (!dsp.audio)
        return;
    uint64_t frames = cycle / DSP_SAMPLE_CYCLES;
    unsigned elapsed = frames - dsp.audio_frames;
    dsp.audio_frames = frames;
    if (elapsed > 48)
        elapsed = 48;
    if (!elapsed)
        return;
    // CH51 receives twelve 32-word bursts per 384-frame half-buffer.
    if (dsp.audio_enable & (1ull << 51))
        for (uint64_t burst = (frames - elapsed) / 32; burst < frames / 32; burst++)
            if (!dsp_audio_frame(51))
                break;
    for (unsigned ch = 8; ch < 58; ch++)
        if (dsp.audio_enable & (1ull << ch))
            for (unsigned i = 0; i < requests[ch] * elapsed; i++)
                if (!dsp_audio_frame(ch))
                    break;
}
static void dsp_audio_tick(void) { dsp_audio_advance(dsp.cycles); }
// DM814x SPRUGZ8G sections 16.2.10.4 and 16.3.8. RGBLCTL/XGBLCTL
// immediately expose the requested value. GBLCTL reads the actual
// synchronized state, two serial bit clocks plus two L4 clocks later.
// Derive each bit clock from the programmed TDM frame and 48 kHz source.
static int dsp_mcasp_index(unsigned port) {
    switch (port) {
    case 0x08038000: return 0;
    case 0x0803c000: return 1;
    case 0x08050000: return 2;
    case 0x0a1a2000: return 3;
    case 0x0a1a8000: return 4;
    case 0x0a1ae000: return 5;
    default: return -1;
    }
}
static unsigned dsp_mcasp_delay(unsigned index, unsigned fmt, unsigned fsctl) {
    unsigned size = (fmt >> 4) & 15, slots = (fsctl >> 7) & 511;
    // Only a supported TDM clock can complete the synchronizer.
    if (size < 3 || !(size & 1) || slots < 2 || (slots > 32 && slots != 384))
        return 0;
    unsigned bits = slots * (size + 1) * 2;
    // McASP0..2 use L4_LS, McASP3..5 L4_HS. Round the combined latency
    // up once in 600 MHz DSP clocks (12,500 cycles per sample frame).
    unsigned mhz = index < 3 ? 110 : 220;
    unsigned denom = mhz * bits;
    return (25000 * mhz + 1200 * bits + denom - 1) / denom;
}
static void dsp_mcasp_global(unsigned port, unsigned index, unsigned off, bool store,
                             uint32_t *value) {
    uint32_t *reg = (uint32_t *)(physical + port + 0x40000000);
    uint32_t active = reg[0x44 / 4];
    for (unsigned tx = 0; tx < 2; tx++) {
        unsigned alias = tx ? 0xa0 : 0x60, mask = 0x1fu << (tx * 8);
        uint64_t *due = &dsp.mcasp_ready[index][tx];
        unsigned requested = reg[alias / 4] & mask;
        if (*due && dsp.cycles >= *due) {
            active = (active & ~mask) | requested;
            *due = 0;
            ++dsp.mcasp_latches;
        }
        if (store && (off == 0x44 || off == alias) && (*value & mask) != requested) {
            requested = *value & mask;
            reg[alias / 4] = requested;
            *due = 0;
        }
        if ((active & mask) != requested && !*due) {
            unsigned delay = dsp_mcasp_delay(index, reg[(alias + 8) / 4], reg[(alias + 12) / 4]);
            if (delay) {
                *due = dsp.cycles + delay;
                if (!dsp.mcasp_latches)
                    fprintf(stderr, "C674x McASP%u GBLCTL %s active=%04x requested=%04x "
                                    "cycles=%llu delay=%u\n", index, tx ? "TX" : "RX", active & mask,
                            requested, (unsigned long long)dsp.cycles, delay);
            }
        }
    }
    reg[0x44 / 4] = active;
    if (!store)
        *value = reg[off / 4];
}
// DSP peripheral aliases share the A8 register backing. Only GPIO bit 21
// belongs to audio. McASP status clears on write-one. Input ports supply silence.
// Transmit ports consume samples without a speaker or synthetic DSP replies.
static bool dsp_audio_io(unsigned addr, bool store, uint32_t *value) {
    if (!store && addr >= 0x09004000 && addr < 0x09005000 && (addr & 31) == 28)
        dsp.audio_poll = true;
    if (addr >= 0x09002200 && addr < 0x09005000)
        dsp_audio_tick();
    if (addr == 0x0900449c && store && (*value & 65535) && !dsp.ch36_programmed) {
        dsp.ch36_programmed = true;
        fprintf(stderr, "C674x first CH36 CCNT=%u pc=%08x task=%08x prior_timeouts=%u\n",
                *value & 65535, dsp.pc, dsp.task, dsp.ccnt_before_setup);
    }
    unsigned shift = (addr & 4) * 8;
    if (store && (addr & ~4u) == 0x09002258)
        dsp.audio_ier &= ~((uint64_t)*value << shift);
    if (store && (addr & ~4u) == 0x09002260)
        dsp.audio_ier |= ((uint64_t)*value << shift);
    if (store && (addr & ~4u) == 0x09002270) {
        uint64_t clear = (uint64_t)*value << shift;
        if (dsp.audio_ipr & clear)
            ++dsp.audio_clears;
        dsp.audio_ipr &= ~clear;
    }
    if (!store && (addr & ~4u) == 0x09002268) {
        *value = dsp.audio_ipr >> shift;
        return true;
    }
    if (!store && (addr & ~4u) == 0x09002250) {
        *value = dsp.audio_ier >> shift;
        return true;
    }
    if (store && addr == 0x09002278 && (*value & 1) && (dsp.audio_ier & dsp.audio_ipr))
        dsp_audio_irq();
    if (store && addr == 0x09002230)
        dsp.audio_enable |= *value;
    if (store && addr == 0x09002228)
        dsp.audio_enable &= ~(uint64_t)*value;
    if (store && addr == 0x09002234)
        dsp.audio_enable |= (uint64_t)*value << 32;
    if (store && addr == 0x0900222c)
        dsp.audio_enable &= ~((uint64_t)*value << 32);
    if (!store && addr == 0x081ac138) {
        memcpy(value, physical + 0x481ac138, 4);
        return true;
    }
    if (addr == 0x081ac02c || addr == 0x081ac134 || addr == 0x081ac148 || addr == 0x081ac14c ||
        addr == 0x081ac034) {
        unsigned gpio = addr + 0x40000000;
        if (store) {
            unsigned old;
            memcpy(&old, physical + gpio, 4);
            old = (old & ~(1u << 21)) | (*value & (1u << 21));
            memcpy(physical + gpio, &old, 4);
        } else
            memcpy(value, physical + gpio, 4);
        return true;
    }
    unsigned port = addr & ~0xfffu;
    unsigned off = addr & 0xfff;
    int index = dsp_mcasp_index(port);
    bool mcasp = index >= 0;
    if (mcasp && (off == 0x44 || off == 0x60 || off == 0xa0)) {
        dsp_mcasp_global(port, (unsigned)index, off, store, value);
        return true;
    }
    if (!(addr & 3) && mcasp && (off == 0xbc || off == 0x7c || off == 0xc0 || off == 0x80)) {
        unsigned bus = addr + 0x40000000;
        if (store) {
            unsigned flags;
            memcpy(&flags, physical + bus, 4);
            flags &= ~*value;
            memcpy(physical + bus, &flags, 4);
        } else
            memcpy(value, physical + bus, 4);
        return true;
    }
    // Late stream setup: 811b314c writes McASP FIFOCTL at +0x1008.
    // 811b2f3c reads EDMA DRAEH3 before setting bit 29.
    if (!(addr & 3) &&
        ((mcasp && off < 0x300) || addr == 0x0a1a3000 || addr == 0x0a1a3008 || addr == 0x08039008 ||
         addr == 0x08039000 || addr == 0x0803d000 || addr == 0x0803d008 || addr == 0x08051008 ||
         addr == 0x0a1a9008 || addr == 0x0a1af008 || (addr >= 0x09000300 && addr < 0x09000400) ||
         (addr >= 0x09002200 && addr < 0x09002280) || (addr >= 0x09004000 && addr < 0x09005000) ||
         addr == 0x081c52c8 || addr == 0x081c52cc || addr == 0x081c52d4 ||
         (addr >= 0x09000600 && addr <= 0x0900060c) || addr == 0x081d4208 ||
         (addr >= 0x081d4210 && addr <= 0x081d421c) || addr == 0x08181570 || addr == 0x08181418 ||
         addr == 0x081815b8 || (addr >= 0x081c5200 && addr <= 0x081c5224) || addr == 0x081c52c0 ||
         addr == 0x08422134 || addr == 0x08422138 || addr == 0x09000244 || addr == 0x09000248 ||
         addr == 0x0900025c || addr == 0x09000284)) {
        unsigned bus = addr + 0x40000000;
        if (store) {
            memcpy(physical + bus, value, 4);
            if (addr == 0x081c5204) {
                unsigned lock = *value & 0x800000 ? 0x101 : 0x600;
                memcpy(physical + bus + 32, &lock, 4);
            }
        } else
            memcpy(value, physical + bus, 4);
        return true;
    }
    return false;
}
static void dsp_sync_mail(void) {
    dsp_mail_level(&dsp, queues[0].count && (enables[1] & 1) && !(physical[0x48140f29] & 63));
}
// A8 sends on queue 0 and polls queue 1. Reading the status registers
// must never consume data. Only a guest load from MESSAGE0 dequeues.
static bool dsp_mail_io(unsigned addr, bool store, uint32_t *value) {
    if (dsp.audio && addr < MAIL_BASE)
        return dsp_audio_io(addr, store, value);
    if (addr < MAIL_BASE || addr >= MAIL_BASE + 0x140 || (addr & 3))
        return false;
    unsigned offset = addr - MAIL_BASE;
    if (store && offset == 0x44 && queues[1].count == 4)
        return false;
    if (offset >= 0x40 && offset < 0x50 && offset != (store ? 0x44u : 0x40u))
        return false;
    if (!store) {
        memcpy(value, physical + addr, 4);
        if (offset == 0x40 && queues[0].count)
            dsp.received++;
    } else if (offset == 0x44)
        dsp.sent++;
    mailbox(offset, store, *value, "DSP");
    dsp_sync_mail();
    return true;
}
