// P0478T programs SHPR3 and IPR before enabling the two M3s. The
// lowest numerical priority wins. For equal priorities the exception
// with the lower vector number wins. BASEPRI=0 disables the threshold.
enum { J5_IRQ_INACTIVE = 256, J5_IRQ_PASSES = 5 };
static unsigned j5_irq_choice(unsigned base, unsigned pend, unsigned tick,
                              unsigned doorbell, unsigned mailbox) {
    unsigned best = base ? base : J5_IRQ_INACTIVE;
    unsigned vec = 0;
    if (pend < best) {
        vec = 14;
        best = pend;
    }
    if (tick < best) {
        vec = 15;
        best = tick;
    }
    if (doorbell < best) {
        vec = 19;
        best = doorbell;
    }
    if (mailbox < best)
        vec = 53;
    return vec;
}
