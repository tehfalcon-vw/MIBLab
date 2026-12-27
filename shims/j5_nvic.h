// P0478T SYS/BIOS thread-mode interrupts. Unicorn reports exception return
// through UC_HOOK_INTR. The guest can switch PSP during its handler, so read
// the actual frame on return, including the guest's alignment padding bit.
#include "j5_priority.h"
static bool dispatch_needed[2];
static unsigned completed[2][64], acknowledged[2];
static unsigned short door[2];
static unsigned enabled[2][8];
static unsigned regval(uc_engine *uc, int reg) {
    unsigned val = 0;
    check_uc(uc_reg_read(uc, reg, &val));
    return val;
}
static void setreg(uc_engine *uc, int reg, unsigned val) { check_uc(uc_reg_write(uc, reg, &val)); }
static unsigned rd(uc_engine *uc, unsigned addr) {
    unsigned val;
    check_uc(uc_mem_read(uc, addr, &val, 4));
    return val;
}
static void wr(uc_engine *uc, unsigned addr, unsigned val) {
    check_uc(uc_mem_write(uc, addr, &val, 4));
}
static const int stacked[] = {UC_ARM_REG_R0,  UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                              UC_ARM_REG_R12, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_XPSR};
static void irq_return(uc_engine *uc, uint32_t num, void *user) {
    unsigned pc = regval(uc, UC_ARM_REG_PC);
    if (num != 8 || pc != 0xfffffffc) {
        fprintf(stderr, "UC exception %d pc=%x lr=%x\n", num, pc, regval(uc, UC_ARM_REG_LR));
        _exit(94);
    }
    unsigned sp = regval(uc, UC_ARM_REG_PSP);
    unsigned id = uc == cores[1], vector = regval(uc, UC_ARM_REG_IPSR);
    if (vector >= 64 || !vector)
        _exit(95);
    completed[id][vector]++;
    unsigned f[8];
    check_uc(uc_mem_read(uc, sp, f, 32));
    setreg(uc, UC_ARM_REG_PSP, sp + 32 + ((f[7] >> 7) & 4));
    wr(uc, 0xe000ed04, rd(uc, 0xe000ed04) & ~511u);
    setreg(uc, UC_ARM_REG_CONTROL, 2);
    setreg(uc, UC_ARM_REG_XPSR, f[7] & ~512u);
    for (unsigned k = 0; k < 6; k++)
        setreg(uc, stacked[k], f[k]);
    setreg(uc, UC_ARM_REG_PC, f[6] | 1);
    dispatch_needed[id] = true;
    uc_emu_stop(uc);
}
// The SYS/BIOS trampoline unmasks PendSV just before the next handler.
// Yield at that boundary and let the normal priority checks run.
static void yield_pending(uc_engine *uc, uint64_t addr, uint32_t size, void *u) {
    if (!regval(uc, UC_ARM_REG_IPSR) && (rd(uc, 0xe000ed04) & (1u << 28))) {
        dispatch_needed[uc == cores[1]] = true;
        uc_emu_stop(uc);
    }
}
static void dispatch(uc_engine *uc, unsigned i, unsigned rounds) {
    static unsigned pending_tick[2], hooked[2];
    // Re-entering the dispatcher after an exception is not a clock edge.
    if (rounds && rounds % 10 == 0 && (rd(uc, 0xe000e010) & 3) == 3)
        pending_tick[i] = 1;
    if (regval(uc, UC_ARM_REG_IPSR) || regval(uc, UC_ARM_REG_PRIMASK) ||
        regval(uc, UC_ARM_REG_CONTROL) != 2)
        return;
    unsigned icsr = rd(uc, 0xe000ed04), pri = rd(uc, 0xe000ed20),
             base = regval(uc, UC_ARM_REG_BASEPRI);
    // Vector 19 is the Ducati inter-core doorbell. The CarCom mailbox
    // table configures vector 53 and user 2's message-ready bit for FIFO 2.
    unsigned pend = (icsr & (1u << 28)) ? (pri >> 16) & 255 : J5_IRQ_INACTIVE;
    unsigned tick = pending_tick[i] ? pri >> 24 : J5_IRQ_INACTIVE;
    unsigned bell = (door[i] & 1) && (enabled[i][0] & 8)
                        ? rd(uc, 0xe000e400) >> 24 : J5_IRQ_INACTIVE;
    unsigned mail = !i && queues[2].count && (enables[2] & 16) && (enabled[i][1] & 32)
                        ? (rd(uc, 0xe000e424) >> 8) & 255 : J5_IRQ_INACTIVE;
    unsigned vec = j5_irq_choice(base, pend, tick, bell, mail);
    if (!vec)
        return;
    if (vec == 14)
        wr(uc, 0xe000ed04, 0);
    else if (vec == 15)
        pending_tick[i] = 0;
    unsigned vtor = rd(uc, 0xe000ed08), entry = rd(uc, vtor + 4 * vec);
    if (!hooked[i]) {
        hooked[i] = 1;
        uc_hook h;
        unsigned a = rd(uc, vtor + 56) & ~1u;
        check_uc(uc_hook_add(uc, &h, UC_HOOK_CODE, yield_pending, NULL, a, a));
    }
    unsigned sp = regval(uc, UC_ARM_REG_SP), addr = (sp - 32) & ~7u;
    unsigned f[8];
    for (unsigned k = 0; k < 8; k++)
        f[k] = regval(uc, stacked[k]);
    f[7] |= (sp & 4) << 7;
    check_uc(uc_mem_write(uc, addr, f, 32));
    setreg(uc, UC_ARM_REG_SP, addr);
    wr(uc, 0xe000ed04, vec);
    setreg(uc, UC_ARM_REG_CONTROL, 0);
    setreg(uc, UC_ARM_REG_XPSR, 0x1000000 | vec);
    setreg(uc, UC_ARM_REG_LR, 0xfffffffd);
    setreg(uc, UC_ARM_REG_PC, entry);
}
