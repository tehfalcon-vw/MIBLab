// P0478T spi-dm816x.so, channel 0. QEMU callbacks run after each access,
// so RX must already hold the head byte when the guest reads it.
enum { SPI_RX_FULL = 4, SPI_END = 1u << 17 };
static struct {
    unsigned total, sent, read, command, enable, status;
    unsigned char fifo[16];
} spi;

static void spi_update(void) {
    put(0x48030118, spi.status);
    events[SPI_IRQ] = spi.status & spi.enable;
}

static bool spi_access(unsigned addr, bool write, unsigned value) {
    if (write && ((addr == 0x48030110 && (value & 2)) || addr == 0x4803017c)) {
        memset(&spi, 0, sizeof spi);
        if (addr == 0x4803017c && width == 8 && (value & 0xffff) == 0x0f0f)
            spi.total = value >> 16;
        spi_update();
        return false; // preserve boot/reset handling in the board
    }
    if (!spi.total) return false;
    if (write && addr == 0x48030118) {
        spi.status &= ~value;
        spi_update();
    } else if (write && addr == 0x4803011c) {
        spi.enable = value;
        spi_update();
    } else if (write && addr == 0x48030138) {
        unsigned n = spi.sent;
        if (n >= spi.total || n - spi.read >= sizeof spi.fifo)
            return true;
        if (n < 4) spi.command = (spi.command << 8) | (value & 255);
        // FAST_READ has a 24-bit address followed by one dummy byte.
        unsigned char byte = 0;
        if (n >= 5 && (spi.command >> 24) == 0x0b)
            byte = flash[(spi.command + n - 5) & 0xffffff];
        spi.fifo[n % sizeof spi.fifo] = byte;
        if (n == spi.read) put(0x4803013c, byte);
        spi.sent++;
        if (spi.sent == spi.total || spi.sent - spi.read == sizeof spi.fifo) {
            spi.status |= spi.sent == spi.total ? SPI_END : SPI_RX_FULL;
            spi_update();
        }
        return true;
    } else if (!write && addr == 0x4803013c && spi.read < spi.sent) {
        spi.read++;
        if (spi.read == spi.total)
            fprintf(stderr, "PQ SPI command=%08x bytes=%u tick=%u\n",
                    spi.command, spi.total, events[M3_TICKS]);
        else if (spi.read < spi.sent)
            put(addr, spi.fifo[spi.read % sizeof spi.fifo]);
    }
    return false;
}
