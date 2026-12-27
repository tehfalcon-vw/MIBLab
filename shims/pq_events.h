// Single writer per word except IRQ_OFFER. Only the A8 consumes that
// one-shot request. Python publishes the board flags and RADIO_VERIFIED.
#include <stdatomic.h>
#include <fcntl.h>
#include <sys/mman.h>
enum {
    DMA_PENDING,
    TO_IMX,
    TO_J5,
    LINK,
    TX_FRAMES,
    RX_FRAMES,
    MAIL_IRQ,
    VISIBLE,
    MIR0,
    MIR1,
    MIR2,
    RESPONSE,
    RESPONSES,
    MATCHES,
    CAR_IN,
    CAR_OUT,
    RADIO_IRQ,
    M3_TICKS,
    TUNER_GPIO,
    TUNER_WAITS,
    TUNER_TIMEOUTS,
    TUNER_ACKS,
    SPI_IRQ,
    FM_SCAN_START,
    AUDIO_IRQ,
    AUDIO_ENABLED,
    EDMA_ENABLED,
    DSP_BUSY,
    IRQ_CLAIM,
    DSP_RESET_TICK,
    AM_SCAN_START,
    RADIO_CHECKPOINT,
    RADIO_PENDING,
    AUDIO_QUERY_TICK,
    FM_BACKGROUND_MUTE,
    FM_FOREGROUND_MUTE,
    RADIO_KHZ,
    RADIO_QUIET,
    RADIO_VERIFIED,
    RADIO_FLUSH_TICK,
    IRQ_ACTIVE,
    IRQ_OFFER,
    VAULT_EPOCH,
    VAULT_BUSY,
    AM_BACKGROUND_MUTE
};
// A request can take several J5 ticks to traverse Qnet. Allow for
// that trip at the edge of a 5 s PersFlushTimer period. Once an actual
// snapshot starts, keep waiting for the PersMaster result on its stack.
static inline unsigned pq_vault_busy(unsigned now, unsigned epoch, unsigned copying) {
    unsigned phase = (now - epoch) % 5000;
    return copying || (epoch && now - epoch < 10000 && (phase >= 4940 || phase < 10));
}
static _Atomic unsigned *events;
static void event_init(void) {
    int fd = open("events", O_RDWR);
    if (fd < 0)
        return;
    events = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (events == MAP_FAILED)
        _exit(87);
}
