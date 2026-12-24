/* Ask the local graphics plugin which visual checkpoints the host has seen.
 * No guest address or host file name is supplied by the sender. */
extern void _exit(int) __attribute__((noreturn));
void _start(void) {
    unsigned stage;
    __asm__ volatile(
        "mov r0,#0\n"
        "push {r0,r1}\n"
        "movw ip,#254\n"
        "movt ip,#0x4d42\n"
        "orr ip,ip,ip\n"
        "pop {r0,r1}\n"
        "mov %0,r0\n"
        : "=r"(stage) : : "r0","r1","ip","memory");
    _exit(stage);
}
