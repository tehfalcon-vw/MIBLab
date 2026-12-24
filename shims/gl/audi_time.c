/* K3345 libeal uses the two NVIDIA EGL clocks before drawing any frame.
 * The isolated host plugin returns monotonic nanoseconds in two stack words. */
typedef unsigned long long ticks;
static ticks frequency(void) { return 1000000000; }
static ticks timestamp(void) {
    unsigned lo,hi;
    __asm__ volatile(
        "push {r0,r1}\n"
        "movw ip,#253\nmovt ip,#0x4d42\norr ip,ip,ip\n"
        "pop {r0,r1}\nmov %0,r0\nmov %1,r1\n"
        : "=r"(lo),"=r"(hi) : : "r0","r1","ip","memory");
    return ((ticks)hi<<32)|lo;
}
static int same(const char *a,const char *b) {
    while (*a && *a==*b) { a++; b++; }
    return *a==*b;
}
typedef void (*clock_fn)(void);
clock_fn eglGetProcAddress(const char *name) {
    if (name && same(name,"eglGetSystemTimeFrequencyNV")) return (clock_fn)frequency;
    if (name && same(name,"eglGetSystemTimeNV")) return (clock_fn)timestamp;
    return 0;
}
