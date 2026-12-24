static unsigned char *peer;
static void sync_peer(void) {
    if (!peer) {
        FILE *f = fopen("bar", "r");
        if (!f)
            return;
        unsigned offset;
        if (fscanf(f, "%x", &offset) != 1 || offset > 0x3ffc0000 || offset % 4096)
            _exit(84);
        fclose(f);
        int fd = open("imxram", O_RDWR);
        if (fd < 0)
            _exit(85);
        peer = mmap(NULL, 0x40000, PROT_READ | PROT_WRITE, MAP_SHARED, fd, offset);
        close(fd);
        if (peer == MAP_FAILED)
            _exit(86);
        put(0x51001728, 0x11);
        fprintf(stderr, "PCIe BAR %08x\n", offset + 0x10000000);
    }
    // Refresh inbound control words at each guest timer acknowledgement.
    unsigned posted = events[TO_J5];
    memcpy(physical + 0x20000000, peer, 0x40000);
    events[VISIBLE] = posted;
}
static void peer_write(unsigned a, unsigned len) {
    unsigned off = a - 0x20000000;
    if (!peer || len > 0x40000 || off > 0x40000 - len)
        return;
    memcpy(peer + off, physical + a, len);
    if (off == 4 && len == 4)
        events[LINK] = *(unsigned *)(physical + a);
}

static unsigned pending;
// The stock QDMA driver chains byte-wide PaRAM sets. Reject other layouts.
static void dma_packet(unsigned base) {
    unsigned tcc = 0;
    for (unsigned i = 0; i < 64; i++) {
        if (base < 0x49007800 || base >= 0x49008000 || (base & 31))
            _exit(88);
        unsigned *d = (unsigned *)(physical + base);
        unsigned addr = d[1], out = d[3], n = d[2] >> 16;
        if ((d[2] & 65535) != 1 || !n || n > 2048 || d[4] != 0x10001)
            _exit(89);
        if (addr >= 0x80000000 && addr < 0x90000000 - n && out >= 0x20000000 &&
            out <= 0x20040000 - n) {
            memcpy(peer + out - 0x20000000, physical + addr, n);
            memcpy(physical + out, physical + addr, n);
            events[TX_FRAMES]++;
        } else if (out >= 0x80000000 && out < 0x90000000 - n && addr >= 0x20000000 &&
                   addr <= 0x20040000 - n) {
            memcpy(physical + out, peer + addr - 0x20000000, n);
            events[RX_FRAMES]++;
        } else
            _exit(90);
        tcc = (d[0] >> 12) & 63;
        if ((d[5] & 65535) == 65535)
            break;
        if (i == 63)
            _exit(92);
        base = 0x49000000 + (d[5] & 65535);
    }
    if (tcc != 54 && tcc != 55)
        _exit(91);
    pending |= 1u << (tcc - 32);
    put(0x4900206c, pending);
    events[DMA_PENDING] = pending;
}
static void notify(unsigned a, unsigned v) {
    if (!events)
        return;
    if (a == 0x481ae194 && (v & 0x2000000))
        events[TO_IMX]++;
    if (a == 0x481ae030 && (v & 0x4000000))
        put(a, 0);
    if (a == 0x49002074) {
        pending &= ~v;
        put(0x4900206c, pending);
        events[DMA_PENDING] = pending;
    }
    if ((a == 0x4900781c || a == 0x49007c1c) && v == 1)
        dma_packet(a - 28);
}
