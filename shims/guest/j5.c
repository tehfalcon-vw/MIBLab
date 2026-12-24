/* P0478T CPU root only. The absent J5 normally supplies event 4,
 * which rearms timer 3 for 10 s. Keep the original alarm active. */
extern void *dlopen(const char *,int);
extern void *dlsym(void *,const char *);
extern int pthread_create(unsigned *,void *,void *(*)(void *),void *);
extern int usleep(unsigned);
extern int write(int,const void *,unsigned);
extern void _exit(int) __attribute__((noreturn));
#define LOG(s) write(1,s "\n",sizeof(s))
#define SUBSCRIBE "_ZN3tsd6common8dispatch14SemaphoreEventC1ERNS0_3ipc6ObjectEjPNS1_14IEventConsumerE"
typedef void (*subscribe_fn)(void *,void *,unsigned,void *);
static void (*post)(void *);
static void *pulse(void *channel) {
    for (;;) {
        usleep(4000000);
        post(channel);
        LOG("MIBLAB-J5 heartbeat");
    }
}
void subscribe(void *,void *,unsigned,void *) __asm__(SUBSCRIBE);
void subscribe(void *event,void *channel,unsigned id,void *consumer) {
    static subscribe_fn original;
    static int started;
    if (!original) {
        void *lib=dlopen("libtsd.common.so",2);
        if (!lib || !(original=(subscribe_fn)dlsym(lib,SUBSCRIBE)) || original==subscribe) {
            LOG("MIBLAB-J5 subscription lookup failed");
            _exit(121);
        }
        post=dlsym(lib,"_ZN3tsd6common3ipc16releaseSemaphoreERNS1_6ObjectE");
    }
    original(event,channel,id,consumer);
    if (!started && id==4 && post &&
        ((unsigned *)__builtin_return_address(0))[0]==0xe5940054) {
        unsigned tid;
        started=1;
        if (pthread_create(&tid,0,pulse,channel)) LOG("MIBLAB-J5 start failed");
        else LOG("MIBLAB-J5 online");
    }
}
