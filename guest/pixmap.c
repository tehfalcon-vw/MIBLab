/* Headless client for the P0867D Screen ABI. Probe offscreen pixmaps only. */
typedef void *Handle;
extern int screen_create_context(Handle*,int), screen_create_pixmap(Handle*,Handle);
extern int screen_set_pixmap_property_iv(Handle,int,int*), screen_create_pixmap_buffer(Handle);
extern int screen_get_pixmap_property_pv(Handle,int,Handle*);
extern int screen_get_buffer_property_pv(Handle,int,Handle*);
extern int screen_fill(Handle,Handle,int*), screen_flush_blits(Handle,int);
extern int screen_blit(Handle,Handle,Handle,int*);
extern int screen_destroy_context(Handle), screen_destroy_pixmap(Handle);
extern void _exit(int);
#define TRY(x) do { if ((x)!=0) _exit(__LINE__); } while (0)
enum { SIZE=5, FORMAT=14, USAGE=48, BUFFER=37, POINTER=34, COLOR=12 };

static volatile unsigned *pixmap(Handle c,Handle *p,Handle *b) {
    int size[]={32,32},format=9,usage=3;
    Handle m=0;
    TRY(screen_create_pixmap(p,c));
    TRY(screen_set_pixmap_property_iv(*p,SIZE,size));
    TRY(screen_set_pixmap_property_iv(*p,FORMAT,&format));
    TRY(screen_set_pixmap_property_iv(*p,USAGE,&usage));
    TRY(screen_create_pixmap_buffer(*p));
    TRY(screen_get_pixmap_property_pv(*p,BUFFER,b));
    TRY(screen_get_buffer_property_pv(*b,POINTER,&m));
    if (!m) _exit(77);
    return m;
}

void _start(void) {
    Handle c=0,p=0,b=0,q=0,d=0;
    TRY(screen_create_context(&c,0));
    volatile unsigned *src=pixmap(c,&p,&b),*dst=pixmap(c,&q,&d);
    int color[]={COLOR,0x11223344,0},background[]={COLOR,0x55667788,0},end[]={0};
    TRY(screen_fill(c,b,color));
    TRY(screen_fill(c,d,background));
    TRY(screen_flush_blits(c,1));
    if(src[0]!=0x11223344 || dst[0]!=0x55667788) _exit(81);
    TRY(screen_blit(c,d,b,end));
    TRY(screen_flush_blits(c,1));
    if(dst[0]!=0x11223344 || dst[31]!=0x11223344) _exit(82);
    TRY(screen_destroy_pixmap(p));
    TRY(screen_destroy_pixmap(q));
    TRY(screen_destroy_context(c));
    _exit(0);
}
