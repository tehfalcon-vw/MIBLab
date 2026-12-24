/* Delphi's boot image has mount but no umount or sync utility. */
extern int umount(const char *,int);
extern int access(const char *,int);
extern void sync(void);
extern void _exit(int) __attribute__((noreturn));
void _start(void) {
    sync();
    if (!access("/dev/sd1lab0t77",0) && umount("/mnt/sd1",0)) _exit(1);
    if (!access("/dev/sd2lab0t77",0) && umount("/mnt/sd2",0)) _exit(1);
    if (!access("/dev/usblab0t77",0) && umount("/mnt/usb",0)) _exit(1);
    _exit(umount("/mnt/persist",0) ? 1 : 0);
}
