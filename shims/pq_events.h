// Single writer per word. The Python qtest controller only samples these.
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
    CAR_OUT
};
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
