// The A8 and M3 write the same UART at 0x48020000 on the A8 thread.
// Keep the guest byte stream intact while the board prints diagnostics.
// A partial final line still belongs in the evidence on QEMU exit.
#include <stdio.h>

static unsigned char uart_line[4096];
static size_t uart_used;

static void j5_uart_flush(void) {
    if (uart_used) {
        fwrite(uart_line, 1, uart_used, stderr);
        uart_used = 0;
    }
}

static void j5_uart_put(unsigned char value) {
    uart_line[uart_used++] = value;
    if (value == '\n' || uart_used == sizeof uart_line)
        j5_uart_flush();
}
