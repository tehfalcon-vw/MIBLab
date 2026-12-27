// Observe the guest-programmed PCIe inbound address translation and GPIO.
#include <glib.h>
#include <qemu-plugin.h>
#include <stdio.h>
#include <unistd.h>
#include <time.h>
#include "pq_events.h"
QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;
static void observe(unsigned cpu, qemu_plugin_meminfo_t info, uint64_t addr, void *pc) {
    struct qemu_plugin_hwaddr *hw = qemu_plugin_get_hwaddr(info, addr);
    if (!hw)
        return;
    unsigned a = qemu_plugin_hwaddr_phys_addr(hw);
    unsigned v = qemu_plugin_mem_get_value(info).data.u32;
    static unsigned bar, mask, target;
    if (a == 0x01ffd010)
        mask = v;
    if (a == 0x01ffc90c)
        bar = v;
    if (a == 0x01ffc918)
        target = v;
    if (a == 0x01ffc908 && (v >> 31) && bar == 0x90000000) {
        if (mask != 0x3ffff || target < 0x10000000 || target > 0x4ffc0000 || target % 4096)
            _exit(81);
        FILE *f = fopen("bar.tmp", "w");
        if (!f)
            _exit(82);
        fprintf(f, "%x\n", target - 0x10000000);
        fclose(f);
        if (rename("bar.tmp", "bar"))
            _exit(83);
    }

    if (a == 0x20ac000 && (v & 64))
        events[TO_J5]++;
}
// CpuWatchdogController::EventReceiver, event 0x07020102. Observe the
// stock store of challenge+1. Never post a semaphore or reply from the host.
static void challenge(unsigned cpu, qemu_plugin_meminfo_t info, uint64_t addr, void *pc) {
    events[RESPONSE] = qemu_plugin_mem_get_value(info).data.u32;
    events[RESPONSES]++;
}
// P0478T i.MX6 CPU root dispatches event 4 to TimerEvent::setTimer(10000, false).
// J5 can accept every response while i.MX6 still expires between messages.
// Record the guest's own timer calls without changing its clock or state.
static void timer_event(unsigned cpu, void *expired) {
    static uint64_t previous;
    static unsigned resets;
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    uint64_t now = (uint64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
    uint64_t gap = previous ? now - previous : 0;
    if (!expired) {
        previous = now;
        resets++;
    }
    fprintf(stderr, "PQ iMX watchdog %s count=%u tick=%u responses=%u accepted=%u host_ms=%llu\n",
            expired ? "expired" : "set", resets, events[M3_TICKS], events[RESPONSES],
            events[MATCHES], (unsigned long long)gap);
}
static void translate(struct qemu_plugin_tb *tb, void *u) {
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); i++) {
        struct qemu_plugin_insn *in = qemu_plugin_tb_get_insn(tb, i);
        uintptr_t pc = qemu_plugin_insn_vaddr(in);
        if (pc == 0x1160a4 || pc == 0x1160a8 || pc == 0x116e18 || pc == 0x116e1c) {
            unsigned op = 0;
            qemu_plugin_insn_data(in, &op, 4);
            bool expired = pc >= 0x116e18;
            if (op == (expired ? 0xe59f1218 : 0xe3021710))
                qemu_plugin_register_vcpu_insn_exec_cb(in, timer_event, QEMU_PLUGIN_CB_NO_REGS,
                                                       (void *)(uintptr_t)expired);
        }
        if (pc == 0x113528 || pc == 0x113524) {
            unsigned op = 0;
            qemu_plugin_insn_data(in, &op, 4);
            if (op == 0xe583101c)
                qemu_plugin_register_vcpu_mem_cb(in, challenge, QEMU_PLUGIN_CB_NO_REGS,
                                                 QEMU_PLUGIN_MEM_W, NULL);
        }
        if (pc >= 0x70000000 && pc < 0x80000000)
            qemu_plugin_register_vcpu_mem_cb(in, observe, QEMU_PLUGIN_CB_NO_REGS, QEMU_PLUGIN_MEM_W,
                                             (void *)pc);
    }
}
QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info, int argc,
                                           char **argv) {
    event_init();
    if (!events)
        return -1;
    qemu_plugin_register_vcpu_tb_trans_cb(id, translate, NULL);
    return 0;
}
