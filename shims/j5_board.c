// Offline J5 A8 with two scheduled M3 cores. McSPI0 read transactions and EDMA RX for P0478T.
#include <glib.h>
#include <qemu-plugin.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;
static unsigned char flash[1 << 24];
static unsigned last_read, last_dest;
static unsigned dsp_reset, dsp_status = 3;
static unsigned phase, command, width, dest, words;

static void put(unsigned address, unsigned value) {
    GByteArray data = {(guint8 *)&value, 4};
    if (qemu_plugin_write_memory_hwaddr(address, &data) != QEMU_PLUGIN_HWADDR_OPERATION_OK)
        _exit(43);
}

#include "pq_events.h"
#include "pq_save.h"
static void confirm_station(void);
#include "j5_mailbox.h"
#include "j5_uart.h"
#include "j5_m3.h"
#include "j5_dsp.h"

#include "j5_dsp_mail.h"
static void report_audio(bool final) {
    DspWait *w = dsp.waits;
    fprintf(stderr,
            "C674x audio CH36_frames=%llu preconfig=%u total=%u "
            "wait15=%u/%u/%u misses=%u/%u/%u max_us=%llu/%llu/%llu "
            "loop2=%llu TSCH=%u TSC_start=%llu final=%u GBLCTL=%u dummy=%llu amp_errors=%u/%u\n",
            (unsigned long long)dsp.ch36_frames, dsp.ccnt_before_setup, dsp.ccnt_timeouts,
            w[0].completed, w[1].completed, w[2].completed,
            w[0].misses, w[1].misses, w[2].misses,
            (unsigned long long)(w[0].longest / 600), (unsigned long long)(w[1].longest / 600),
            (unsigned long long)(w[2].longest / 600), (unsigned long long)dsp.loop2_runs,
            dsp.cr[11], (unsigned long long)dsp.tsc_start, (unsigned)final, dsp.mcasp_latches,
            (unsigned long long)dsp.audio_dummy, dsp.amp_start, dsp.amp_end);
}
// P0478T tsd.mibstd2.audio.audiomgr (both variants). Observe the
// serialized request at fp - 684 and the first reply at fp - 672.
// These slots share a stack frame even when command argument sizes vary.
static struct {
    uint64_t result;
    unsigned requests, replies, retries, slowest;
} audio_client;

#include "pq_intc.h"
static PqIntc intc;

static void audio_query(unsigned cpu, qemu_plugin_meminfo_t info, uint64_t addr, void *site) {
    if (qemu_plugin_mem_size_shift(info) != 2)
        return;
    unsigned tick = events[M3_TICKS];
    if ((uintptr_t)site == 0x25bb00) {
        audio_client.requests++;
        audio_client.result = addr + 12;
        events[AUDIO_QUERY_TICK] = tick;
    } else if (audio_client.requests && addr == audio_client.result) {
        unsigned elapsed = tick - events[AUDIO_QUERY_TICK];
        if (elapsed > audio_client.slowest)
            audio_client.slowest = elapsed;
        if (qemu_plugin_mem_get_value(info).data.u32)
            audio_client.replies++;
        else
            audio_client.retries++;
        events[AUDIO_QUERY_TICK] = 0;
        audio_client.result = UINT64_MAX;
    }
}

// Include the partial final interval, even if the last wait completed
// immediately before QEMU stopped. This callback only reads host counters.
static void report_at_exit(void *opaque) {
    if (dsp.edma_enabled) {
        report_audio(true);
        fprintf(stderr, "PQ INTC claims=%u spurious=%u late_release=%u\n",
                intc.claims, intc.spurious, intc.late);
        fprintf(stderr, "PQ INTC masked=%u nested=%u retired=%u\n",
                intc.masked, intc.nested, intc.retired);
        fprintf(stderr, "PQ INTC entries=%u delivered=%u refused=%u\n",
                intc.entries, intc.delivered, intc.refused);
        fprintf(stderr, "PQ AudioClient requests=%u replies=%u retries=%u max_ticks=%u\n",
                audio_client.requests, audio_client.replies, audio_client.retries, audio_client.slowest);
    }
    j5_uart_flush();
}
static void schedule_dsp(void) {
    if (dsp.ddr && !dsp_reset && !dsp.stop) {
        dsp_audio_tick();
        dsp_sync_mail();
        unsigned long long before = dsp.issued;
        dsp_tick();
        if ((dsp.issued / 8000000 != before / 8000000) || dsp.stop)
            fprintf(stderr,
                    "C674x service issued=%llu IRQ=%u RX=%u TX=%u switches=%u reserved=%u queue0=%u "
                    "queue1=%u pc=%08x EDMA=%u clears=%u loop8=%llu ccnt_timeouts=%u\n",
                    dsp.issued, dsp.interrupts, dsp.received, dsp.sent, dsp.switches, dsp.reserved,
                    queues[0].count, queues[1].count, dsp.pc, dsp.audio_irqs, dsp.audio_clears,
                    (unsigned long long)dsp.loop8_runs, dsp.ccnt_timeouts);
        if (dsp.edma_enabled && (before / 64000000 != dsp.issued / 64000000 || dsp.stop))
            report_audio(false);
        if (before < 6800000 && dsp.issued >= 6800000)
            fprintf(stderr,
                    "C674x progress instructions=%llu compact=%llu ISTP=%08x INTMUX3=%08x "
                    "timer_reload=%08x\n",
                    dsp.issued, dsp.compact, dsp.cr[5], dsp.mux[2], dsp.timer[16]);
        if (dsp.stop)
            fprintf(stderr,
                    "C674x ISTP=%08x INTMUX=%08x/%08x/%08x timer_reload=%08x queue0=%u queue1=%u "
                    "enable=%x\n",
                    dsp.cr[5], dsp.mux[0], dsp.mux[1], dsp.mux[2], dsp.timer[16], queues[0].count,
                    queues[1].count, enables[1]);
    }
}
#include "j5_pcie.h"
static unsigned receive(unsigned size) {
    unsigned result = 0;
    if ((command >> 24) != 3 || (command & 0xffffff) > sizeof flash - size)
        _exit(44);
    while (size--)
        result = (result << 8) | flash[command++ & 0xffffff];
    return result;
}

#include <openssl/evp.h>

static void read_sram(unsigned addr, void *out, unsigned len) {
    if (addr < 0x40300000 || len > 0x40000 || addr > 0x40340000 - len)
        _exit(50);
    GByteArray *data = g_byte_array_new();
    if (qemu_plugin_read_memory_hwaddr(addr, data, len) != QEMU_PLUGIN_HWADDR_OPERATION_OK)
        _exit(51);
    memcpy(out, data->data, len);
    g_byte_array_unref(data);
}

static int verify_header(const unsigned char *message, const unsigned char *signature) {
    // PKCS#1 RSAPublicKey from the pinned P0478T CertPK record.
    unsigned char der[270] = {0x30, 0x82, 1, 0x0a, 2, 0x82, 1, 1, 0};
    for (unsigned i = 0; i < 256; i++)
        der[9 + i] = flash[(0x34b - i) ^ 3];
    memcpy(der + 265, "\x02\x03\x01\x00\x01", 5);
    const unsigned char *p = der;
    EVP_PKEY *key = d2i_PublicKey(EVP_PKEY_RSA, NULL, &p, sizeof der);
    EVP_MD_CTX *ctx = EVP_MD_CTX_new();
    int ok = key && ctx && EVP_DigestVerifyInit(ctx, NULL, EVP_sha256(), NULL, key) == 1 &&
             EVP_DigestVerify(ctx, signature, 256, message, 40) == 1;
    EVP_MD_CTX_free(ctx);
    EVP_PKEY_free(key);
    return ok;
}

static unsigned char expected_hash[32];
static void monitor(unsigned service, unsigned params) {
    unsigned args[5];
    read_sram(params, args, sizeof args);
    if ((service == 0x2e || service == 0x2c) && args[0] == 0) {
        fprintf(stderr, "Unsupported SMC %x, failure returned\n", service);
        return;
    }
    if (service != 12 || args[0] != 4 || args[2] != 40 || args[4] != 255)
        _exit(52);
    unsigned char message[40], signature[256];
    read_sram(args[1], message, sizeof message);
    read_sram(args[3] + 24, signature, sizeof signature);
    int valid = verify_header(message, signature);
    if (!valid) {
        fprintf(stderr, "header rejected\n");
        _exit(68);
    }
    memcpy(expected_hash, message + 8, 32);
    // Exercise rejection using a host-only copy. Guest and stock bytes are untouched.
    message[0] ^= 1;
    if (verify_header(message, signature))
        _exit(69);
    fprintf(stderr, "Negative signature test passed\n");
    fprintf(stderr, "RSA-SHA256 header verified\n");
    put(0x4fff0008, valid ? 0 : 1);
}

#include "j5_aes.h"
static J5Aes pio;
static unsigned key[4], iv[4];

// P0478T programs AES and SHA via two SRAM buffers and the local DMA engine.
static void accelerator(unsigned a, unsigned v) {
    static EVP_CIPHER_CTX *cipher;
    static EVP_MD_CTX *hash;
    static unsigned src, dst, blocks, input, remaining, mode;
    unsigned char buf[16384];
    if (a >= 0x411a1030 && a < 0x411a1040)
        key[((a >> 2) & 3) ^ 2] = v;
    if (a >= 0x411a1040 && a < 0x411a1050)
        iv[(a >> 2) & 3] = v;
    switch (a) {
    case 0x411a1050:
        mode = v;
        break;
    case 0x41101048:
        remaining = v;
        if (!hash)
            hash = EVP_MD_CTX_new();
        if (!hash || !EVP_DigestInit_ex(hash, EVP_sha256(), NULL))
            _exit(53);
        break;
    case 0x411e009c:
        src = v;
        break;
    case 0x411e0100:
        dst = v;
        break;
    case 0x411e0098:
        blocks = v;
        break;
    case 0x411a1084:
        if ((v & 0x60) != 0x60)
            break;
        if (src != dst || !blocks || blocks > sizeof buf / 16 || mode != 0x28)
            _exit(54);
        unsigned len = blocks * 16;
        read_sram(src, buf, len);
        if (!cipher)
            cipher = EVP_CIPHER_CTX_new();
        int n;
        if (!cipher ||
            !EVP_DecryptInit_ex(cipher, EVP_aes_128_cbc(), NULL, (unsigned char *)key,
                                (unsigned char *)iv) ||
            !EVP_CIPHER_CTX_set_padding(cipher, 0))
            _exit(55);
        memcpy(iv, buf + len - 16, 16);
        if (!EVP_DecryptUpdate(cipher, buf, &n, buf, len) || n != len)
            _exit(56);
        GByteArray data = {buf, len};
        if (qemu_plugin_write_memory_hwaddr(dst, &data) != QEMU_PLUGIN_HWADDR_OPERATION_OK)
            _exit(57);
        put(0x411e008c, 0x38);
        break;
    case 0x411e015c:
        input = v;
        break;
    case 0x411e0140:
        if (!(v & 0x80))
            break;
        unsigned size = MIN(remaining, sizeof buf);
        read_sram(input, buf, size);
        if (!hash || !size || !EVP_DigestUpdate(hash, buf, size))
            _exit(58);
        remaining -= size;
        if (!remaining) {
            unsigned digest[8];
            if (!EVP_DigestFinal_ex(hash, (unsigned char *)digest, NULL))
                _exit(59);
            if (memcmp(expected_hash, digest, 32))
                _exit(64);
            fprintf(stderr, "Payload digest verified\n");
            for (unsigned i = 0; i < 8; i++)
                put(0x41101020 + 4 * i, digest[i]);
        }
        put(0x411e014c, 0x38);
        break;
    }
}

#include "j5_radio.h"
#include "j5_spi.h"
// QEMU calls this on the A8 before the first handler instruction. Only
// the CPU side can publish a real SIR_IRQ value. qtest still lowers the
// pin and clears the latch, so the line-down rendezvous remains ordered.
static void irq_entry(unsigned cpu, enum qemu_plugin_discon_type type,
                      uint64_t from, uint64_t to, void *opaque) {
    if (!events || !events[EDMA_ENABLED])
        return;
    if (!physical)
        map_physical();
    unsigned offer = atomic_exchange(&events[IRQ_OFFER], 0);
    unsigned mask = offer && offer <= 96 ? events[MIR0 + (offer - 1) / 32] : UINT32_MAX;
    unsigned vector = pq_intc_vector(&intc, offer, mask, events[IRQ_ACTIVE]);
    __atomic_store_n((uint32_t *)(physical + 0x48200040), vector, __ATOMIC_RELEASE);
}

static void store(unsigned cpu, qemu_plugin_meminfo_t info, uint64_t addr, void *pc) {
    static unsigned params;
    if (released == 12) {
        struct qemu_plugin_hwaddr *hw = qemu_plugin_get_hwaddr(info, addr);
        if (hw)
            addr = qemu_plugin_hwaddr_phys_addr(hw);
    }
    if (released == 12 && events && (addr & ~UINT64_C(4095)) == 0x481ac000 &&
        qemu_plugin_mem_is_store(info))
        tuner_gpio_write(addr, qemu_plugin_mem_get_value(info).data.u32);
    if (released == 12 && events && (addr & ~UINT64_C(4095)) == 0x48030000 &&
        spi_access(addr, qemu_plugin_mem_is_store(info), qemu_plugin_mem_get_value(info).data.u32))
        return;
    if (released == 12 && radio_page(addr)) {
        radio_access(addr, qemu_plugin_mem_is_store(info), qemu_plugin_mem_get_value(info).data.u32);
        return;
    }
    if (addr == 0x4802e03c && !qemu_plugin_mem_is_store(info)) {
        static gint64 start;
        if (!start)
            start = g_get_monotonic_time();
        put(addr, 0xffffb1e0u + 20 * ((g_get_monotonic_time() - start) % 1000));
    }
    if (peer && addr >= 0x20000000 && addr < 0x20040000 && qemu_plugin_mem_is_store(info))
        peer_write(addr, 1u << qemu_plugin_mem_size_shift(info));
    if (addr >= MAIL_BASE && addr < MAIL_BASE + 0x140)
        mailbox(addr - MAIL_BASE, qemu_plugin_mem_is_store(info),
                qemu_plugin_mem_get_value(info).data.u32, "A8");
    if (released == 12 && addr >= AES_CTRL && addr < AES_DATA_BASE + 16)
        aes_pio(&pio, addr, qemu_plugin_mem_get_value(info).data.u32,
                qemu_plugin_mem_is_store(info), key, iv);
    // Latch the vector only when the A8 actually reads INTCPS_SIR_IRQ.
    // Counting writes to NEWIRQAGR also counts spurious interrupts.
    if (events && addr == 0x48200040 && !qemu_plugin_mem_is_store(info)) {
        unsigned vector = qemu_plugin_mem_get_value(info).data.u32;
        if (vector < 96) {
            pq_intc_claim(&intc, vector, events[MIR0 + vector / 32], events[IRQ_ACTIVE]);
            if (events[EDMA_ENABLED])
                events[IRQ_ACTIVE] = vector + 1;
            events[IRQ_CLAIM] = ((events[IRQ_CLAIM] + 256) & ~255u) | vector;
            if (events[EDMA_ENABLED] && physical && events[M3_TICKS]) {
                // qtest runs on another thread. Returning immediately
                // let the A8 take dozens of IRQs before the line fell.
                // Watch the shared SIR word. Bound this rendezvous even
                // if the controller pauses or exits with IRQ asserted.
                uint32_t *sir = (uint32_t *)(physical + 0x48200040);
                for (unsigned n = 0; n < 10 && pq_sir_load(sir) == vector; ++n)
                    g_usleep(4);
                if (pq_sir_load(sir) == vector) {
                    ++intc.late;
                    // Give the host I/O thread time to lower the line.
                    // A descheduled controller still cannot re-enter the
                    // same handler after QNX masks the source.
                    gint64 until = g_get_monotonic_time() + 8000;
                    while (pq_sir_load(sir) == vector && g_get_monotonic_time() < until)
                        g_usleep(32);
                    if (pq_sir_retire(sir, vector))
                        ++intc.retired;
                }
            }
        } else {
            ++intc.spurious;
            // With the I/O thread parked, a retired source leaves the
            // external level high. Yield instead of burning a CPU until
            // qtest lowers the line. Never present that vector twice.
            if (events[EDMA_ENABLED])
                g_usleep(64);
        }
    }
    if (addr < 0x41000000 || addr >= 0x60000000)
        return;
    if (!qemu_plugin_mem_is_store(info))
        return;
    unsigned v = qemu_plugin_mem_get_value(info).data.u32;
    if (addr >= 0x48200080 && addr < 0x482000e0) {
        static unsigned masks[3];
        unsigned bank = (addr - 0x48200080) / 32, off = addr & 31;
        if (off == 4)
            masks[bank] = v;
        else if (off == 8)
            masks[bank] &= ~v;
        else if (off == 12)
            masks[bank] |= v;
        put(0x48200084 + 32 * bank, masks[bank]);
        if (events)
            events[MIR0 + bank] = masks[bank];
    }
    if (peer)
        notify(addr, v);
    if (addr >= 0x41100000 && addr < 0x41200000)
        accelerator(addr, v);
    if (addr == 0x481c504c || addr == 0x481c5144 || addr == 0x481c50b4 || addr == 0x481c5264 ||
        addr == 0x481c5204 || addr == 0x481c5294 || addr == 0x481c5234 || addr == 0x481c5084)
        put(addr + 32, v & 0x800000 ? 0x101 : 0x600);
    switch (addr) {
    case 0x4fff0004:
        if ((uintptr_t)pc == 0x20)
            params = v;
        break;
    case 0x4fff0000:
        if ((uintptr_t)pc == 0x24)
            monitor(v, params);
        break;
    case 0x48200048:
        // QNX has masked the claimed vector. Only now allow the
        // controller to offer another source, respecting the new MIR.
        if (!events || !events[EDMA_ENABLED])
            put(0x48200040, 0xffffffff);
        else if (v & 1)
            events[IRQ_ACTIVE] = 0;
        break;
    case 0x4802e028:
        if (events)
            sync_peer();
        if (v & 2) {
            schedule_m3();
            confirm_station();
            tuner_tick();
            // The DSP interpreter shares the A8 thread. Let the IRQ
            // controller distinguish this work from actual A8 runtime.
            if (events && dsp.edma_enabled)
                events[DSP_BUSY] = 1;
            schedule_dsp();
            if (events && dsp.edma_enabled)
                events[DSP_BUSY] = 0;
        }
        break;
    case 0x4802e038:
        if ((v & 1) && (uintptr_t)pc >= 0xf0000000) {
            FILE *f = fopen("armed", "w");
            if (!f)
                _exit(67);
            fclose(f);
        }
        break;
    case 0x47401014:
    case 0x47401814:
        put(addr, v & ~1u);
        break;
    case 0x48180a14:
        // DSP reset status, write one to clear (imageloader +0x1704).
        if (released == 12)
            put(addr, dsp_status &= ~v);
        break;
    case 0x48180a10:
        if (released == 12) {
            unsigned falling = dsp_reset & ~v & 3;
            dsp_reset = v & 3;
            if (events && dsp_reset == 3)
                events[DSP_RESET_TICK] = events[M3_TICKS];
            dsp_status |= falling;
            put(addr + 4, dsp_status);
            fprintf(stderr, "DSP reset=%u status=%u at %p\n", v, dsp_status, pc);
            if ((falling & 1) && !dsp_reset) {
                dsp_local = physical + 0x40800000;
                dsp_io = dsp_mail_io;
                dsp_boot(physical + 0x80000000);
                dsp.audio = events && events[AUDIO_ENABLED];
                dsp.edma_enabled = dsp.audio && events[EDMA_ENABLED];
                if (dsp.edma_enabled)
                    dsp.advance_audio = dsp_audio_advance;
#ifdef J5_DSP_STARTUP
                dsp.allow_reserved = true;
#endif
            }
        }
        break;
    case 0x48180b10:
        if (!(v & 4))
            release_core(0);
        if (!(v & 8))
            release_core(1);
        break;
    case 0x48140e0c:
        put(addr, v | 0x20);
        break;
    case 0x48180518:
    case 0x48180508:
        put(addr, v | 0x300);
        break;
    case 0x48181400:
        put(addr, v | 0x100000);
        break;
    case 0x48020000:
        if ((uintptr_t)pc != 0x403018f4)
            j5_uart_put(v);
        break;
    case 0x48181410:
    case 0x4818140c:
        put(addr, v | 0x100);
        break;
    case 0x48180400:
        put(addr, v | 0x700);
        break;
    case 0x48030110:
        // spi-dm816x.so 0x27f0 waits for bit 0 after requesting a soft reset.
        if (released == 12 && (v & 2)) {
            put(addr, (v & ~2u) | 1);
            phase = command = 0;
            fprintf(stderr, "McSPI reset complete at %p\n", pc);
        }
        break;
    case 0x4803012c:
        width = 1 + ((v >> 7) & 31);
        break;
    case 0x48030134:
        if (!v && last_read) {
            // Compare SRAM with the selected variant before TechniBoot uses it.
            GByteArray *data = g_byte_array_new();
            if (qemu_plugin_read_memory_hwaddr(last_dest, data, words * 4) !=
                QEMU_PLUGIN_HWADDR_OPERATION_OK)
                _exit(47);
            for (unsigned i = 0; i < words * 4; i++)
                if (data->data[i] != flash[last_read + (i ^ 3)])
                    _exit(48);
            g_byte_array_unref(data);
            last_read = 0;
            fprintf(stderr, "SRAM verified\n");
        }
        if (!v)
            phase = command = 0;
        break;
    case 0x48030138:
        if (phase < 4) {
            command = (command << 8) | (v & 255);
            if (++phase == 4)
                fprintf(stderr, "SPI %08x\n", command);
            put(0x4803013c, 0);
        } else {
            if (width == 8 && (command >> 24) == 11) {
                // P0478T runtime fast read sends one dummy byte after its 24-bit address.
                if (phase == 4) {
                    phase++;
                    put(0x4803013c, 0);
                } else {
                    put(0x4803013c, flash[command & 0xffffff]);
                    command = 0xb000000 | ((command + 1) & 0xffffff);
                }
                break;
            }
            if (width != 16)
                _exit(45);
            put(0x4803013c, receive(2));
        }
        break;
    case 0x4900422c:
        dest = v;
        break;
    case 0x49004228:
        words = v >> 16;
        break;
    case 0x4900423c:
        if (!v)
            break;
        if (v != 1 || phase != 4 || width != 32)
            fprintf(stderr, "EDMA pc %p v %x phase %x width %x dest %x\n", pc, v, phase, width,
                    dest);
        if (v != 1 || phase != 4 || width != 32 || !words || dest < 0x40300000 ||
            dest > 0x40340000 - words * 4)
            _exit(46);
        if (words < 100)
            fprintf(stderr, "DMA %08x -> %08x (%u bytes)\n", command, dest, words * 4);
        last_dest = dest;
        last_read = command & 0xffffff;
        for (unsigned i = 0; i < words; ++i)
            put(dest + 4 * i, receive(4));
        put(addr, 0);
        break;
    }
}

static void user_svc(unsigned cpu, void *opaque) {
    static unsigned calls;
    if (++calls == 100)
        fprintf(stderr, "QNX user SVC x100\n");
}

// MainWatchdogController::EventReceiver, event 0x07020101. Only count
// the successful comparison branch with the matching i.MX6 response.
static unsigned reply, last_sequence;
static void observe_reply(unsigned cpu, qemu_plugin_meminfo_t info, uint64_t addr, void *pc) {
    reply = qemu_plugin_mem_get_value(info).data.u32;
}
static void accepted(unsigned cpu, void *pc) {
    unsigned sequence = events[RESPONSES];
    if (sequence > last_sequence && reply == events[RESPONSE]) {
        last_sequence = sequence;
        events[MATCHES]++;
        fprintf(stderr, "Native watchdog accepted sequence=%u response=%u\n", sequence, reply);
    }
}
// Observe the stock Si476x wait return and its -1 fallthrough even when
// the QNX logger filters these messages. Neither hook changes guest state.
static void tuner_wait(unsigned cpu, void *word) {
    unsigned count = ++events[(uintptr_t)word];
    if ((uintptr_t)word == TUNER_TIMEOUTS && count <= 5)
        fprintf(stderr, "PQ tuner INT timeout tick=%u waits=%u pending=%x gpio=%x enabled=%x bus=%x\n",
                events[M3_TICKS], events[TUNER_WAITS], tuner_ready, events[TUNER_GPIO],
                tuner_enabled, events[RADIO_IRQ]);
}

static PqSave radio_save;

static void radio_progress(const char *action, unsigned tick) {
    fprintf(stderr, "PQ radio save %s kHz=%u tick=%u\n", action, radio_save.station, tick);
    events[RADIO_KHZ] = radio_save.station;
    events[RADIO_QUIET] = radio_save.quiet_tick;
    events[RADIO_PENDING] = radio_save.state != PQ_CLEAN;
}

static void confirm_station(void) {
    if (radio_save.quiet_tick && events && pq_confirm(&radio_save, events[RADIO_VERIFIED]))
        radio_progress("verified", events[M3_TICKS]);
}

static void radio_record(unsigned cpu, qemu_plugin_meminfo_t info, uint64_t addr, void *arg) {
    enum PqSaveSite site = (enum PqSaveSite)(uintptr_t)arg;
    qemu_plugin_mem_value raw = qemu_plugin_mem_get_value(info);
    bool wide = site == PQ_KEY || site == PQ_ITEM || site == PQ_COPY;
    if (qemu_plugin_mem_size_shift(info) != (wide ? 3 : 2))
        return;
    unsigned tick = events[M3_TICKS];
    // Keep the foreground DSI writer out of the native vault copy.
    // The empty timer path has a result but no copy to timestamp.
    if (site == PQ_COPY && raw.data.u64 == (UINT64_C(5052) << 32)) {
        events[VAULT_BUSY] = 1;
        events[VAULT_EPOCH] = tick;
    } else if (site == PQ_RESULT && !events[VAULT_BUSY]) {
        events[VAULT_EPOCH] = tick;
    }
    const char *action = pq_observe(&radio_save, site, addr,
                                    wide ? raw.data.u64 : raw.data.u32, tick);
    if (site == PQ_RESULT && !radio_save.copying[0] && !radio_save.copying[1])
        events[VAULT_BUSY] = 0;
    if (site == PQ_RESULT && radio_save.quiet_tick && raw.data.u32 == 1)
        events[RADIO_FLUSH_TICK] = tick;
    if (action)
        radio_progress(action, tick);
}

// Stock DSIPersistence.flushSQLDatabase calls the wrapper that flushes
// eMMC and sends ackFlush. Dispatch alone cannot certify a successful save.
static void dsi_flush(unsigned cpu, void *arg) {
    fprintf(stderr, "PQ DSI flushSQLDatabase tick=%u\n", events[M3_TICKS]);
}

// P0478T PersMaster on Plus and Nav (four bytes earlier). Match the
// exact ARM load as well as the address in the shared QNX address space.
static void trace_persistence(struct qemu_plugin_insn *in, uintptr_t pc) {
    static const struct { unsigned pc, op; enum PqSaveSite site; } sites[] = {
        {0x1330b0, 0xe14b0ff4, PQ_COPY},
        {0x157604, 0xe593100c, PQ_NS},   {0x15760c, 0xe1c321d0, PQ_KEY},
        {0x13371c, 0xe14980d4, PQ_ITEM}, {0x133b98, 0xe51c0224, PQ_RESULT}
    };
    for (unsigned i = 0; i < sizeof sites / sizeof sites[0]; ++i) {
        if (pc != sites[i].pc && pc + 4 != sites[i].pc)
            continue;
        unsigned op = 0;
        if (qemu_plugin_insn_data(in, &op, 4) == 4 && op == sites[i].op)
            qemu_plugin_register_vcpu_mem_cb(in, radio_record, QEMU_PLUGIN_CB_NO_REGS,
                sites[i].site == PQ_COPY ? QEMU_PLUGIN_MEM_W : QEMU_PLUGIN_MEM_R,
                (void *)(uintptr_t)sites[i].site);
    }
}

// P0478T DSIAMFMTunerProxy dispatchers load frequency in kHz from
// event+12 after the successful event cast. The touch scale uses
// selectFrequency. Band changes and startup use selectStation.
static void station_event(unsigned cpu, qemu_plugin_meminfo_t info, uint64_t addr, void *arg) {
    unsigned khz = qemu_plugin_mem_get_value(info).data.u32, tick = events[M3_TICKS];
    fprintf(stderr, "PQ DSI AMFM %s kHz=%u tick=%u\n", (const char *)arg, khz, tick);
    if (events[RADIO_CHECKPOINT] && pq_select(&radio_save, khz, tick))
        radio_progress("pending", tick);
}

// DigitalBandScan_Init builds the FM list before touching 0x61. If the
// user switches to AM between nearby FM commands, the current foreground
// station no longer explains the gap. Record each original decision in Hz.
static struct {
    GString *items;
    unsigned candidate;
    bool started, considered, allowed, appended;
} fm_list;

static void fm_list_value(unsigned cpu, qemu_plugin_meminfo_t info, uint64_t addr, void *arg) {
    unsigned value = qemu_plugin_mem_get_value(info).data.u32;
    if ((uintptr_t)arg == 0x488428) {
        if (fm_list.started)
            return; // Later lists are partial, interleaved batches.
        fm_list.started = true;
        fm_list.items = g_string_sized_new(1100);
        fprintf(stderr, "PQ FM list start=%u selected=%u\n", events[M3_TICKS], value);
    } else if (fm_list.items) {
        fm_list.candidate = value;
        fm_list.considered = true;
        fm_list.allowed = fm_list.appended = false;
    }
}

static void fm_list_step(unsigned cpu, void *arg) {
    if (!fm_list.items)
        return;
    switch ((uintptr_t)arg) {
    case 0x4884a4: fm_list.allowed = true; break;
    case 0x4884ec: fm_list.appended = true; break;
    case 0x488590:
        if (fm_list.considered && fm_list.items->len < 2048) {
            char result = fm_list.appended ? '+' : fm_list.allowed ? '?' : '-';
            g_string_append_printf(fm_list.items, "%c%u", result, fm_list.candidate);
        }
        fm_list.considered = false;
        break;
    case 0x4885a0:
        fprintf(stderr, "PQ FM list end=%u entries=%s\n", events[M3_TICKS], fm_list.items->str);
        g_string_free(fm_list.items, TRUE);
        fm_list.items = NULL;
        break;
    }
}

static void trace_fm_list(struct qemu_plugin_insn *in, uintptr_t pc) {
    static const struct { unsigned nav, op; } sites[] = {
        {0x488428, 0xe50b0088}, {0x48847c, 0xe51b3034}, {0x4884a4, 0xe51b0080},
        {0x4884ec, 0xebff9f6c}, {0x488590, 0xe2877001}, {0x4885a0, 0xe24b0068}
    };
    for (unsigned i = 0; i < sizeof sites / sizeof sites[0]; ++i) {
        uintptr_t site = sites[i].nav;
        // Plus places the same ARM instructions 0xc8 bytes earlier.
        if (pc != site && pc + 0xc8 != site)
            continue;
        unsigned op = 0;
        if (qemu_plugin_insn_data(in, &op, 4) != 4 || op != sites[i].op)
            continue;
        if (i < 2)
            qemu_plugin_register_vcpu_mem_cb(in, fm_list_value, QEMU_PLUGIN_CB_NO_REGS,
                i ? QEMU_PLUGIN_MEM_R : QEMU_PLUGIN_MEM_W, (void *)site);
        else
            qemu_plugin_register_vcpu_insn_exec_cb(in, fm_list_step, QEMU_PLUGIN_CB_NO_REGS,
                                                  (void *)site);
    }
}


// The two P0478T FM state machines run concurrently. Timestamp Mute_entry
// through SetNewQuality in J5 ticks, including any time queued behind the
// other receiver. This is an observation, never a source of timer events.
static void fm_quality(unsigned cpu, void *arg) {
    uintptr_t pc = (uintptr_t)arg;
    unsigned fg = pc == 0x497dd8 || pc == 0x497ea0 || pc == 0x4ad4c4 || pc == 0x4ad58c;
    unsigned now = events[M3_TICKS];
    // Expose each outstanding request independently. qtest can leave
    // time for the A8 before I2C starts or after the last bus IRQ.
    unsigned slot = fg ? FM_FOREGROUND_MUTE : FM_BACKGROUND_MUTE;
    if (pc == 0x484a90 || pc == 0x484b58 || pc == 0x497dd8 || pc == 0x497ea0) {
        events[slot] = now;
    } else if (events[slot]) {
        fprintf(stderr, "PQ FM %s mute=%u quality=%u\n",
                fg ? "foreground" : "background", events[slot], now);
        events[slot] = 0;
    }
}

// The AM scan runs back-to-back on receiver 0x61. A foreground
// switch can stall it before the first I2C command. The worker's own
// SetActTokenResponse is the end of the request, including the RSQ read.
static void am_response(unsigned cpu, void *arg) {
    unsigned now = events[M3_TICKS], start = events[AM_BACKGROUND_MUTE];
    if ((uintptr_t)arg == 0x476f08 || (uintptr_t)arg == 0x476e40) {
        if (start)
            fprintf(stderr, "PQ AM background missing response mute=%u tick=%u\n", start, now);
        events[AM_BACKGROUND_MUTE] = now;
    } else if (start) {
        fprintf(stderr, "PQ AM background mute=%u response=%u\n", start, now);
        events[AM_BACKGROUND_MUTE] = 0;
    }
}

// P0478T J5e.Radio entry points for TuneFrequency{AM,FM}HdSM_SetTuneError.
// The background AM path may execute without any visible UART diagnostic.
static void tune_error(unsigned cpu, void *arg) {
    uintptr_t pc = (uintptr_t)arg;
    bool am = pc == 0x492344 || pc == 0x49240c || pc == 0x4beeac || pc == 0x4bef74;
    fprintf(stderr, "PQ tune error band=%s pc=%06x tick=%u\n", am ? "AM" : "FM",
            (unsigned)pc, events[M3_TICKS]);
}

static void translate(struct qemu_plugin_tb *tb, void *opaque) {
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); i++) {
        struct qemu_plugin_insn *in = qemu_plugin_tb_get_insn(tb, i);
        uintptr_t pc = qemu_plugin_insn_vaddr(in);
        if ((pc == 0x25bb00 || pc == 0x25bb74) && events && events[EDMA_ENABLED]) {
            bool request = pc == 0x25bb00;
            unsigned op = 0;
            if (qemu_plugin_insn_data(in, &op, 4) == 4 && op == (request ? 0xe50b12ac : 0xe50b02a0))
                qemu_plugin_register_vcpu_mem_cb(in, audio_query, QEMU_PLUGIN_CB_NO_REGS,
                    QEMU_PLUGIN_MEM_W, (void *)pc);
        }
        if (pc >= 0x488360 && pc <= 0x4885a0 && events && events[EDMA_ENABLED])
            trace_fm_list(in, pc);
        if ((pc == 0x11f90c || pc == 0x11f908) && events && events[RADIO_CHECKPOINT]) {
            unsigned op = 0;
            if (qemu_plugin_insn_data(in, &op, sizeof op) == 4 && op == 0xebffb972)
                qemu_plugin_register_vcpu_insn_exec_cb(in, dsi_flush, QEMU_PLUGIN_CB_NO_REGS, NULL);
        }
        if (pc >= 0x1330ac && pc <= 0x15760c && events && events[RADIO_CHECKPOINT])
            trace_persistence(in, pc);
        if (events && events[EDMA_ENABLED] &&
            (pc == 0x21cff4 || pc == 0x21d01c || pc == 0x21cc48 || pc == 0x21cc70)) {
            // Plus and Nav have a 0x28 offset between these dispatchers.
            unsigned op = 0;
            if (qemu_plugin_insn_data(in, &op, sizeof op) == 4 && op == 0xe592100c)
                qemu_plugin_register_vcpu_mem_cb(in, station_event, QEMU_PLUGIN_CB_NO_REGS,
                    QEMU_PLUGIN_MEM_R, pc >= 0x21cff4 ? "selectStation" : "selectFrequency");
        }
        if (events && events[EDMA_ENABLED] &&
            (pc == 0x476f08 || pc == 0x476e40 || pc == 0x477138 || pc == 0x477070)) {
            unsigned op = 0;
            if (qemu_plugin_insn_data(in, &op, sizeof op) == 4 && op == 0xe1a0c00d)
                qemu_plugin_register_vcpu_insn_exec_cb(in, am_response, QEMU_PLUGIN_CB_NO_REGS, (void *)pc);
        }
        if (events && events[EDMA_ENABLED] &&
            (pc == 0x484a90 || pc == 0x484b58 || pc == 0x4925e8 || pc == 0x4926b0 ||
             pc == 0x497dd8 || pc == 0x497ea0 || pc == 0x4ad4c4 || pc == 0x4ad58c)) {
            unsigned op = 0;
            if (qemu_plugin_insn_data(in, &op, sizeof op) == 4 && op == 0xe1a0c00d)
                qemu_plugin_register_vcpu_insn_exec_cb(in, fm_quality, QEMU_PLUGIN_CB_NO_REGS, (void *)pc);
        }
        if (events && events[EDMA_ENABLED] &&
            (pc == 0x492344 || pc == 0x49240c || pc == 0x4beeac || pc == 0x4bef74 ||
             pc == 0x3e5120 || pc == 0x3e5148 || pc == 0x4926d4 || pc == 0x49279c ||
             pc == 0x4ad5a0 || pc == 0x4ad668)) {
            unsigned op = 0;
            if (qemu_plugin_insn_data(in, &op, sizeof op) == 4 && op == 0xe1a0c00d)
                qemu_plugin_register_vcpu_insn_exec_cb(in, tune_error, QEMU_PLUGIN_CB_NO_REGS, (void *)pc);
        }
        if (events && (pc == 0x52cd1c || pc == 0x52cd24 ||
                       pc == 0x52cde4 || pc == 0x52cdec)) {
            unsigned op = 0;
            qemu_plugin_insn_data(in, &op, sizeof op);
            bool failure = pc == 0x52cd24 || pc == 0x52cdec;
            if (op == (failure ? 0xe3550013u : 0xe3700001u))
                qemu_plugin_register_vcpu_insn_exec_cb(
                    in, tuner_wait, QEMU_PLUGIN_CB_NO_REGS,
                    (void *)(uintptr_t)(failure ? TUNER_TIMEOUTS : TUNER_WAITS));
        }
        if (events && (pc == 0x1188b0 || pc == 0x1188b4 || pc == 0x1189e4 || pc == 0x1189e8)) {
            unsigned op = 0;
            qemu_plugin_insn_data(in, &op, 4);
            if (op == 0xe5951008)
                qemu_plugin_register_vcpu_mem_cb(in, observe_reply, QEMU_PLUGIN_CB_NO_REGS,
                                                 QEMU_PLUGIN_MEM_R, NULL);
            if (op == 0xe593304c)
                qemu_plugin_register_vcpu_insn_exec_cb(in, accepted, QEMU_PLUGIN_CB_NO_REGS, NULL);
        }
        if (pc >= 0x01000000 && pc < 0x02000000) {
            unsigned opcode = 0;
            if (qemu_plugin_insn_data(in, &opcode, sizeof opcode) == 4 && opcode == 0xef000000)
                qemu_plugin_register_vcpu_insn_exec_cb(in, user_svc, QEMU_PLUGIN_CB_NO_REGS,
                                                       (void *)pc);
        }
        qemu_plugin_register_vcpu_mem_cb(in, store, QEMU_PLUGIN_CB_NO_REGS, QEMU_PLUGIN_MEM_RW,
                                         (void *)pc);
    }
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info, int argc,
                                           char **argv) {
    event_init();
    FILE *f = fopen("flash.bin", "rb");
    if (!f || fread(flash, 1, sizeof flash, f) != sizeof flash)
        return -1;
    fclose(f);
    if (events && events[EDMA_ENABLED])
        qemu_plugin_register_vcpu_discon_cb(id, QEMU_PLUGIN_DISCON_INTERRUPT, irq_entry, NULL);
    qemu_plugin_register_vcpu_tb_trans_cb(id, translate, NULL);
    qemu_plugin_register_atexit_cb(id, report_at_exit, NULL);
    return 0;
}
