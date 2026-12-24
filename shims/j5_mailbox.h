// main.root table at 0x1f9b58, IRQ handler at 0x11f07c. All CPUs run on
// one thread. The A8 callback follows the load, Unicorn precedes it.
#define MAIL_BASE 0x480c8000u
static struct fifo {
    unsigned words[4], head, count;
} queues[4];
static unsigned enables[4];

static void refresh_mail(void) {
    unsigned ready = 0;
    for (unsigned i = 0; i < 4; i++) {
        struct fifo *q = &queues[i];
        if (q->count)
            ready |= 1u << (2 * i);
        put(MAIL_BASE + 0x40 + 4 * i, q->count ? q->words[q->head] : 0);
        put(MAIL_BASE + 0x80 + 4 * i, q->count == 4);
        put(MAIL_BASE + 0xc0 + 4 * i, q->count);
    }
    for (unsigned i = 0; i < 4; i++) {
        unsigned reg = MAIL_BASE + 0x100 + 16 * i;
        put(reg, ready);
        put(reg + 4, ready & enables[i]);
        put(reg + 8, enables[i]);
    }
    if (events)
        events[MAIL_IRQ] = ready & enables[0];
}

static void mailbox(unsigned offset, bool write, unsigned value, const char *cpu) {
    if (offset >= 0x100 && offset < 0x140 && write) {
        unsigned id = (offset - 0x100) / 16;
        if ((offset & 15) == 8)
            enables[id] |= value;
        if ((offset & 15) == 12)
            enables[id] &= ~value;
    } else if (offset >= 0x40 && offset < 0x50) {
        unsigned index = (offset - 0x40) / 4;
        struct fifo *q = &queues[index];
        if (write) {
            if (q->count == 4)
                _exit(93);
            q->words[(q->head + q->count) % 4] = value;
            q->count++;
        } else {
            if (!q->count)
                return;
            value = q->words[q->head];
            q->head = (q->head + 1) % 4;
            q->count--;
        }
        if (events && !write && index == 2 && !strcmp(cpu, "M3-0"))
            events[CAR_IN]++;
        if (events && !write && index == 3 && !strcmp(cpu, "A8"))
            events[CAR_OUT]++;
        static unsigned reports[4][2];
        if (reports[index][write]++ < 2)
            fprintf(stderr, "Mailbox %s %s queue %u word %08x\n", cpu,
                    write ? "posted" : "received", index, value);
    } else
        return;
    refresh_mail();
}
