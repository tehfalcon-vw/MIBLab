// P0478T OMAP I2C unit 1. Only control-plane transactions, no RF source.
#include <stdint.h>
#include <stdbool.h>

typedef struct {
    uint8_t reply[256];
    uint16_t property[65536], frequency;
    bool complete, identified, fm;
} PqTuner;

static PqTuner tuners[3];

// P0478T GPIO bank 2, IRQ 33. The ISR tests pins in order and
// writes back the full status word even though it handles just one pin.
#define TUNER_PINS 0x1c0000u
static uint32_t tuner_ready, tuner_enabled, tuner_start[3], tuner_busy;

static void tuner_publish(void) {
    uint32_t pending = tuner_ready & tuner_enabled;
    // Do not change the visible line between the ISR's status read and
    // write. Rotate priority after service so background scanning cannot
    // starve another tuner when completions overlap.
    static unsigned next;
    uint32_t pin = events[TUNER_GPIO] & pending;
    if (!pin && pending) {
        for (unsigned k = 0; k < 3; k++) {
            unsigned bit = (next + k) % 3;
            if (pending & (1u << (18 + bit))) {
                pin = 1u << (18 + bit);
                next = (bit + 1) % 3;
                break;
            }
        }
    }
    put(0x481ac030, pin);
    events[TUNER_GPIO] = pin;
}

static void tuner_gpio_write(unsigned addr, unsigned value) {
    switch (addr) {
    case 0x481ac038: tuner_enabled |= value & TUNER_PINS; break;
    case 0x481ac03c: tuner_enabled &= ~value; break;
    case 0x481ac030:
        if (value & events[TUNER_GPIO]) {
            tuner_ready &= ~events[TUNER_GPIO];
            events[TUNER_ACKS]++;
        }
        break;
    default: return;
    }
    tuner_publish();
}

static void tuner_tick(void) {
    if (!tuner_busy) return;
    for (unsigned i = 0; i < 3; i++) {
        // Allow the bus transfer to finish before signaling chip readiness.
        // Slave 0x63 drives pin 18, 0x62 pin 19, 0x61 pin 20.
        if ((tuner_busy & (1u << i)) && events[M3_TICKS] - tuner_start[i] >= 3) {
            tuner_busy &= ~(1u << i);
            tuner_ready |= 1u << (20 - i);
            tuner_publish();
        }
    }
}

static void radio_command(unsigned index, const uint8_t *cmd, unsigned count) {
    PqTuner *t = &tuners[index];
    // A status poll with CTS disabled and no new tune or RDS data
    // must not re-trigger the foreground status handler on its own.
    bool quiet = index && count == 2 && (cmd[0] == 0x32 || cmd[0] == 0x35) &&
                 !t->complete && t->property[0] == 0x0404;
    if (!quiet) {
        // A second FIFO write cannot postpone an existing ready edge.
        if (!(tuner_busy & (1u << index)))
            tuner_start[index] = events[M3_TICKS];
        tuner_busy |= 1u << index;
    }
    uint8_t *r = t->reply;
    memset(r, 0, sizeof t->reply);
    unsigned id = count >= 4 ? cmd[2] * 256u + cmd[3] : 0;
    // Eight-byte tuner download records are acknowledged as opaque data.
    if (count == 8) { r[0] = 0x80; return; }
    // 0x61 scans in the background while 0x62/63 handle foreground
    // tunes. Both use the A8 radio worker. Timestamp the newest request
    // so an earlier tuner's RDS read cannot end a concurrent window.
    // The first background mute starts before FM_TUNE. On P0478T
    // 0x61 sends five bytes starting 1a 03 with property 0 set to 0404.
    // Waiting for 30 lost up to 183 ticks of the window. Only schedule
    // host time here. The guest must still tune and read RSQ.
    bool setup = !index && count == 5 && cmd[0] == 0x1a && cmd[1] == 3 &&
                 t->property[0] == 0x0404 && events[EDMA_ENABLED];
    // The AM background scan has two extra reads (45,47) before RSQ.
    // Without service between timer edges the next mute can consume
    // the preceding tune's 200 ms timeout on Plus.
    bool am = events[EDMA_ENABLED] && cmd[0] == 0x40 && count >= 4;
    // The background receiver issues another AM tune every 30-40 ticks.
    // It needs the extra bus service, but extending the FM sleep each
    // time stretches an entire 3000-tick J5 watchdog period beyond 10 s.
    if (am && !index)
        events[AM_SCAN_START] = events[M3_TICKS];
    else if (setup || am || (cmd[0] == 0x30 && count >= 4))
        events[FM_SCAN_START] = events[M3_TICKS];
    switch (cmd[0]) {
    case 1: case 0x11: // Power up/down
        t->complete = false;
        break;
    case 2: // PART_INFO, Si4761 A41
        r[1] = 'A'; r[2] = 61; r[3] = '4'; r[4] = '1'; r[8] = 6;
        if (!t->identified)
            fprintf(stderr, "PQ tuner 0x%x PART_INFO Si4761 A41 ROM=%u\n", index + 0x61, r[8]);
        t->identified = true;
        break;
    case 0x12: // FUNC_INFO
        r[1] = 1; r[2] = 4; r[3] = 2;
        break;
    case 0x13:
        if (count == 6) t->property[id] = cmd[4] * 256u + cmd[5];
        break;
    case 0x14:
        r[2] = t->property[id] >> 8;
        r[3] = t->property[id];
        break;
    case 0x30: case 0x40: // FM/AM tune
        if (count >= 4) {
            if (t->frequency != id)
                fprintf(stderr, "PQ tuner 0x%x %s tune=%u\n", index + 0x61,
                        cmd[0] == 0x30 ? "FM" : "AM", id);
            t->fm = cmd[0] == 0x30;
            t->frequency = id;
            t->complete = true;
        }
        break;
    case 0x32: case 0x42: // RSQ
        // Model a valid in-band FM completion until INTACK. No RF level,
        // RDS data or audio is synthesized. Never carry FM status into AM.
        if (cmd[0] == 0x32 && t->fm && t->complete &&
            t->frequency >= 8750 && t->frequency <= 10800)
            r[2] = 1;
        r[3] = t->frequency >> 8;
        r[4] = t->frequency;
        if (count > 1 && (cmd[1] & 1)) t->complete = false;
        break;
    default:
        // Unmodeled control commands receive only the ready bit.
        break;
    }
    r[0] = 0x80 | t->complete;
}

static inline bool radio_page(uint64_t addr) {
    uint64_t page = addr & ~UINT64_C(4095);
    return page == 0x4819c000 || page == 0x4819e000 || page == 0x4802a000;
}

// J5e.AudioMgr uses OMAP unit 0 at 0x4819e000, IRQ 31. Model the
// observed register transfers only. No host audio or physical devices.
typedef struct {
    uint8_t index, data[256];
} AudioRegisters;

static AudioRegisters *audio_device(unsigned address) {
    static AudioRegisters codecs[2], controls[3];
    if (address == 0x18 || address == 0x19)
        return &codecs[address - 0x18];
    if (address >= 0x68 && address <= 0x6a)
        return &controls[address - 0x68];
    return NULL;
}

static void audio_access(unsigned off, bool write, unsigned value, bool reset) {
    static unsigned address, length, status, pos;
    static AudioRegisters *active;
    const unsigned base = 0x4819e000;
    if (reset) {
        active = NULL;
        status = length = pos = address = 0;
    }
    if (write && off == 0xac) address = value;
    if (write && off == 0x98) length = value;
    if (write && off == 0x28) {
        status &= ~value;
        // The guest ISR masks the FIFO count to six bits and writes
        // XDR back after draining it. Reissue XDR for the next chunk.
        if (active && (value & 0x4000) && pos < length) {
            status = 0x4000;
            put(base + 0xc0, length-pos > 63 ? 63 : length-pos);
        }
    }
    if (write && off == 0xa4) {
        active = NULL;
        status = pos = 0;
        if (value & 1) {
            if (length && length <= ((value & 0x200) ? 128u : 63u))
                active = audio_device(address);
            if (!active) {
                status = 2;
            } else if (value & 0x200) {
                status = 0x4000;
                put(base + 0xc0, length > 63 ? 63 : length);
            } else {
                status = 0x2000;
                put(base + 0xc0, length << 8);
                put(base + 0x9c, active->data[active->index]);
            }
        }
    }
    if (off == 0x9c && active && (status & (write ? 0x4000 : 0x2000))) {
        if (!write) {
            active->index++;
        } else if (!pos) {
            active->index = value;
        } else {
            // Page zero, software reset. Without completion the driver
            // reads register 1 a thousand times before continuing.
            if (address <= 0x19 && !active->data[0] && active->index == 1 && value == 1)
                memset(active->data, 0, sizeof active->data);
            else
                active->data[active->index] = value;
            active->index++;
        }
        if (++pos == length) {
            status = 4;
            active = NULL;
            put(base + 0xa4, 0x8000);
        } else if (!write) {
            put(base + 0x9c, active->data[active->index]);
        }
    }
    put(base + 0x28, status);
    events[AUDIO_IRQ] = status;
}

static void radio_access(unsigned addr, bool write, unsigned value) {
    static unsigned slave, length, irq, pos, active;
    static bool tx;
    static uint8_t data[256];
    unsigned base = addr & ~4095u, off = addr & 4095;
    bool reset = write && off == 0x10 && (value & 2);
    if (reset) put(base + 0x90, 1); // SYSS reset done
    if (base == 0x4819e000 && events && events[AUDIO_ENABLED]) {
        audio_access(off, write, value, reset);
        return;
    }
    if (base != 0x4819c000 || !events) return;
    if (reset) irq = length = active = 0;
    if (write && off == 0xac) slave = value;
    if (write && off == 0x98) length = value;
    if (write && off == 0x28) irq &= ~value;
    if (write && off == 0xa4) {
        irq = active = pos = 0;
        if (value & 1) {
            if (slave < 0x61 || slave > 0x63 || !length || length > 63) {
                irq = 2; // NACK, unsupported address or FIFO count
            } else {
                active = slave;
                tx = (value & 0x200) != 0;
                irq = tx ? 0x4000 : 0x2000; // XDR/RDR
                if (!tx) put(base + 0x9c, tuners[active - 0x61].reply[0]);
                put(base + 0xc0, tx ? length : length << 8);
            }
        }
    }
    if (off == 0x9c && active && write == tx && pos < length && length <= 63) {
        unsigned index = active - 0x61;
        if (tx) data[pos] = value;
        if (++pos == length) {
            if (tx) radio_command(index, data, length);
            active = 0;
            irq = 4; // ARDY
            put(base + 0xa4, 0x8000);
        } else if (!tx) {
            put(base + 0x9c, tuners[index].reply[pos]);
        }
    }
    put(base + 0x28, irq);
    events[RADIO_IRQ] = irq;
}
