/* Fetch a fixed-size input record using the local QEMU plugin. */
extern void _exit(int) __attribute__((noreturn));
extern int write(int,const void *,unsigned);
extern int usleep(unsigned);
extern int umount(const char *,int);
extern void sync(void);
static unsigned char data[65536];
void _start(void) {
    unsigned key, start, end;
    /* Keep the shell responsive without spawning a process per tick.
       Return periodically so the shell can check HMI liveness. */
    // Fault in every destination page before the virtual device writes it.
    for (unsigned i=0; i<sizeof data; i+=4096) data[i]=0;
    data[sizeof data-1]=0;
    for (int poll=0; poll<100; ++poll) {
        __asm__ volatile(
            "mov r0,#0\n"
            "mov r1,%3\n"
            "push {r0,r1,r2,r3}\n"
            "movw ip,#255\n"
            "movt ip,#0x4d42\n"
            "orr ip,ip,ip\n"
            "pop {r0,r1,r2,r3}\n"
            "mov %0,r0\nmov %1,r1\nmov %2,r2\n"
            : "=r"(key),"=r"(start),"=r"(end) : "r"(data) : "r0","r1","r2","r3","ip","memory");
        if (key || usleep(50000)) break;
    }
    if (key == 40) {
        if (!start || start>sizeof data) _exit(41);
        if(write(1,data,start)!=(int)start) _exit(41);
    }
    if (key >= 36 && key <= 38) {
        sync();
        if (umount(key==36?"/mnt/sd1":key==37?"/mnt/sd2":"/mnt/usb",0)) _exit(41);
    }
    if (key == 98) {
        unsigned char data[8]={start>>24,start>>16,start>>8,start,end>>24,end>>16,end>>8,end};
        if (write(1,data,8)!=8) _exit(97);
    }
    _exit(key);
}
