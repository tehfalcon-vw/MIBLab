static void dsp_sync_mail(void) {
    dsp_mail_level(&dsp, queues[0].count && (enables[1] & 1) && !(physical[0x48140f29] & 63));
}
// A8 sends on queue 0 and polls queue 1. Reading the status registers
// must never consume data. Only a guest load from MESSAGE0 dequeues.
static bool dsp_mail_io(unsigned addr, bool store, uint32_t *value) {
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
