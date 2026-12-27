// Ducati Cortex-M3 reset and bounded startup slices, run on the A8 thread.
#include <unicorn/unicorn.h>
static uc_engine *cores[2];
static unsigned released;
// The A8 and M3 engines execute serially. All three see the same file-backed
// bytes for DDR and the upper SRAM page, including writes after first access.
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
static unsigned char *physical;
static void map_physical(void) {
    int fd = open("physical", O_RDWR);
    struct stat st;
    size_t length = (size_t)3072 << 20;
    if (fd < 0 || fstat(fd, &st) || st.st_size != length)
        _exit(70);
    physical = mmap(NULL, length, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (physical == MAP_FAILED)
        _exit(71);
}
static void check_uc(uc_err);
#include "j5_nvic.h"
#include "j5_eeprom.h"
static PqEeprom ee;
static void local_io(uc_engine *uc, uc_mem_type type, uint64_t addr, int size, int64_t value,
                     void *opaque) {
    if (type == UC_MEM_WRITE && (addr == 0x481a415c || addr == 0x481a4160)) {
        if (!ee.data) {
            int fd = open("eeprom", O_RDWR);
            struct stat st;
            if (fd < 0 || fstat(fd, &st) || st.st_size != 65536)
                _exit(72);
            ee.data = mmap(NULL, 65536, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
            close(fd);
            if (ee.data == MAP_FAILED)
                _exit(73);
        }
        if (addr == 0x481a415c) {
            eeprom_select(&ee, value & 1);
            if (!(value & 1) && ee.command == 2 && ee.count > 3)
                fprintf(stderr, "EEPROM cmd=%u bytes=%u reads=%u writes=%u\n", ee.command,
                        ee.count, ee.reads, ee.writes);
        } else
            wr(uc, 0x481a4164, eeprom_transfer(&ee, value));
    }
    if ((addr == 0x40001000 || addr == 0x40001002) && size == 2) {
        unsigned id = (addr - 0x40001000) / 2;
        if (type == UC_MEM_WRITE) {
            if (id == (uc == cores[1]) && (door[id] & 1) && !value &&
                regval(uc, UC_ARM_REG_IPSR) == 19)
                acknowledged[id]++;
            door[id] = value;
        } else
            check_uc(uc_mem_write(uc, addr, &door[id], 2));
    }
    if (addr >= 0xe000e100 && addr < 0xe000e1a0 && (addr & 127) < 32) {
        unsigned *en = &enabled[uc == cores[1]][(addr & 31) / 4];
        if (type == UC_MEM_WRITE) {
            if (addr & 128)
                *en &= ~value;
            else
                *en |= value;
        } else
            wr(uc, addr, *en);
    }
    if (addr >= MAIL_BASE && addr < MAIL_BASE + 0x140) {
        // Keep the pre-load value in Unicorn until the instruction completes.
        if (type == UC_MEM_READ)
            check_uc(uc_mem_write(uc, addr, physical + addr, size));
        mailbox(addr - MAIL_BASE, type == UC_MEM_WRITE, value, uc == cores[1] ? "M3-1" : "M3-0");
    }
    if (addr == 0xe000e018 && type == UC_MEM_READ) {
        unsigned tick, reload;
        check_uc(uc_mem_read(uc, addr, &tick, 4));
        check_uc(uc_mem_read(uc, addr - 4, &reload, 4));
        tick = tick > 16 ? tick - 16 : reload & 0xffffff;
        check_uc(uc_mem_write(uc, addr, &tick, 4));
    }
    if (addr == 0x481a0110 && type == UC_MEM_WRITE && (value & 2)) {
        unsigned ready = 1;
        check_uc(uc_mem_write(uc, 0x481a0114, &ready, 4));
    }
    if (addr == 0x48442054 && type == UC_MEM_WRITE && value == 2) {
        unsigned ready = 1;
        check_uc(uc_mem_write(uc, 0x48442058, &ready, 4));
    }
    if (addr == 0x55082010 && type == UC_MEM_WRITE && value == 2) {
        unsigned ready = 1;
        check_uc(uc_mem_write(uc, 0x55082014, &ready, 4));
    }
    if (addr == 0x40000ca8 && type == UC_MEM_READ) {
        unsigned op;
        check_uc(uc_mem_read(uc, addr, &op, 4));
        op &= ~0x400;
        check_uc(uc_mem_write(uc, addr, &op, 4));
    }
    if (addr == 0x48020000 && type == UC_MEM_WRITE)
        j5_uart_put(value);
}

static void check_uc(uc_err err) {
    if (err) {
        fprintf(stderr, "Unicorn: %s\n", uc_strerror(err));
        _exit(60);
    }
}

static bool map_page(uc_engine *uc, uc_mem_type type, uint64_t addr, int size, int64_t value,
                     void *opaque) {
    unsigned page = addr & ~4095u;
    if (page == 0x40001000 || page == 0x40000000 || page == 0xe000e000 || page == 0xe00ff000) {
        check_uc(uc_mem_map(uc, page, 4096, UC_PROT_READ | UC_PROT_WRITE));
        unsigned id = uc == cores[1];
        if (page == 0xe00ff000)
            check_uc(uc_mem_write(uc, 0xe00fffe0, &id, 4));
        return true;
    }
    // Nav M30 PC 80408184 writes 41141084 during longer live sessions.
    // Expose the existing A8 backing page, without executable permission.
    if (page == 0x41141000) {
        check_uc(uc_mem_map_ptr(uc, page, 4096, UC_PROT_READ | UC_PROT_WRITE, physical + page));
        fprintf(stderr, "M3 shared MMIO page %08x\n", page);
        return true;
    }
    if (page == 0x4033f000 || (page >= 0x80000000 && page < 0x90000000)) {
        check_uc(uc_mem_map_ptr(uc, page, 4096, UC_PROT_ALL, physical + page));
        return true;
    }
    if (page == 0x55082000 || (page >= 0x48000000 && page < 0x49000000)) {
        GByteArray *data = g_byte_array_new();
        if (qemu_plugin_read_memory_hwaddr(page, data, 4096) != QEMU_PLUGIN_HWADDR_OPERATION_OK)
            _exit(61);
        check_uc(uc_mem_map(uc, page, 4096, UC_PROT_ALL));
        check_uc(uc_mem_write(uc, page, data->data, 4096));
        g_byte_array_unref(data);
        return true;
    }
    fprintf(stderr, "M3 unmapped %x type %d\n", (unsigned)addr, type);
    return false;
}

static void release_core(unsigned id) {
    unsigned mask = 4u << id;
    if (released & mask)
        return;
    if (!physical)
        map_physical();
    GByteArray *ram = g_byte_array_new();
    if (qemu_plugin_read_memory_hwaddr(0x55020000, ram, 65536) != QEMU_PLUGIN_HWADDR_OPERATION_OK)
        _exit(62);
    unsigned *vec = (unsigned *)ram->data;
    unsigned sp = vec[0], reset = vec[1], entry = vec[0x10c / 4];
    fprintf(stderr, "M3-%u sp %x reset %x entry %x\n", id, sp, reset, entry);
    uc_engine *uc;
    check_uc(uc_open(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS, &uc));
    check_uc(uc_ctl_set_cpu_model(uc, UC_CPU_ARM_CORTEX_M3));
    cores[id] = uc;
    unsigned request = vec[0x110 / 4];
    check_uc(uc_mem_map_ptr(uc, 0, 65536, UC_PROT_ALL, physical + 0x55020000));
    uc_hook hook;
    check_uc(uc_hook_add(uc, &hook, UC_HOOK_INTR, irq_return, NULL, 1, 0));
    check_uc(uc_hook_add(uc, &hook, UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, local_io, NULL,
                         0xe000e000, 0xe000efff));
    // Only these two M3-local pages and the L4 peripheral window have
    // device callbacks. Shared SRAM and the 0x41141000 page are direct
    // memory mappings. A no-op callback on each poll delayed A8 IRQs.
    check_uc(uc_hook_add(uc, &hook, UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, local_io, NULL,
                         0x40000000, 0x40001fff));
    check_uc(uc_hook_add(uc, &hook, UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, local_io, NULL,
                         0x48000000, 0x55082fff));
    check_uc(uc_hook_add(uc, &hook, UC_HOOK_MEM_UNMAPPED, map_page, NULL, 1, 0));
    check_uc(uc_reg_write(uc, UC_ARM_REG_SP, &sp));
    check_uc(uc_emu_start(uc, reset, 0, 0, 5));
    unsigned ack, pc;
    check_uc(uc_reg_read(uc, UC_ARM_REG_PC, &pc));
    check_uc(uc_mem_read(uc, 0x110, &ack, 4));
    if (pc != (entry & ~1u) || ack != 0)
        _exit(63);
    if (qemu_plugin_read_memory_hwaddr(0x55020110, ram, 4) != QEMU_PLUGIN_HWADDR_OPERATION_OK ||
        *(unsigned *)ram->data != ack || !request)
        _exit(68);
    g_byte_array_unref(ram);
    fprintf(stderr, "M3-%u shared reset %x -> %x\n", id, request, ack);
    released |= mask;
    put(0x48180b14, released);
    fprintf(stderr, "M3-%u reset acknowledged at %08x\n", id, pc);
    // Only this core executes between the two samples. P0478T diagnostics
    // initializes the first word of its DDR region with a self pointer.
    unsigned before = *(unsigned *)(physical + 0x80600000);
    check_uc(uc_emu_start(uc, entry, 0, 0, 1500000));
    if (id == 1) {
        unsigned after;
        check_uc(uc_mem_read(uc, 0x80600000, &after, 4));
        if (before || after != 0x80600000 || *(unsigned *)(physical + 0x80600000) != after)
            _exit(69);
        fprintf(stderr, "M3-1 DDR %08x -> %08x\n", before, after);
    }
}

#include "j5_m3_budget.h"
static void m3_budget(uc_engine *uc, uint64_t pc, uint32_t size, void *opaque) {
    if (!j5_m3_charge(opaque, physical + 0x80000000, pc, size))
        check_uc(uc_emu_stop(uc));
}

static void schedule_m3(void) {
    static unsigned rounds;
    if (released != 12)
        return;
    rounds++;
    if (events) events[M3_TICKS] = rounds;
    if (rounds % 1000 == 0 && ee.data)
        fprintf(stderr, "EEPROM reads=%u writes=%u\n", ee.reads, ee.writes);
    for (unsigned i = 0; i < 2; i++) {
        // uc_emu_stop at EXC_RETURN or the SYS/BIOS trampoline yields
        // the host, not the CPU's whole next tick. On the coupled audio
        // board one pass per tick delayed HWINFO behind mailbox traffic.
        // Bound the work to four handlers plus one thread-mode slice.
        static unsigned resumed[2], left[2];
        static uc_hook block[2];
        // The native DSP and both M3s share the A8 thread. Count one
        // block at a time to avoid a host callback per Thumb instruction.
        // Keep the exact reset probes and the non-audio board unchanged.
        if (events && events[EDMA_ENABLED] && !block[i]) {
            check_uc(uc_hook_add(cores[i], &block[i], UC_HOOK_BLOCK, m3_budget, &left[i], 1, 0));
            check_uc(uc_ctl_flush_tb(cores[i]));
        }
        unsigned pc;
        for (unsigned pass = 0; pass < J5_IRQ_PASSES; pass++) {
            if (pass)
                resumed[i]++;
            dispatch_needed[i] = false;
            dispatch(cores[i], i, pass ? 0 : rounds);
            check_uc(uc_reg_read(cores[i], UC_ARM_REG_PC, &pc));
            if (!pc)
                _exit(66);
            left[i] = J5_M3_BUDGET;
            uc_err err = uc_emu_start(cores[i], pc | 1u, 0, 0, block[i] ? 0 : J5_M3_BUDGET);
            if (err)
                fprintf(stderr, "failed core%u pc=%x lr=%x\n", i, regval(cores[i], UC_ARM_REG_PC),
                        regval(cores[i], UC_ARM_REG_LR));
            check_uc(err);
            if (!dispatch_needed[i] || !events || !events[EDMA_ENABLED])
                break;
        }
        if (rounds % 500 == 0)
            fprintf(stderr, "NVIC M%u SysTick=%u PendSV=%u intercore=%u ack=%u mailbox=%u resumed=%u\n", i,
                    completed[i][15], completed[i][14], completed[i][19], acknowledged[i],
                    completed[i][53], resumed[i]);
        if (rounds <= 10 || rounds % 100 == 0)
            fprintf(stderr, "M3-%u slice %u pc %08x\n", i, rounds, pc);
    }
}
