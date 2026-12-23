/* Delphi ARM32 Screen blitter. Only CPU-mapped packed 32-bit surfaces.
 * Offsets reflect the P0867D module ABI. Screen owns the mappings. */
typedef unsigned U;
typedef struct {
    U width, height, format, reserved[5], bytes, offset, fields[2], stride, flags;
    U *pixels;
} Surface;
typedef struct { int x,y,w,h; } Rect;
typedef struct {
    Rect src,dst;
    int mode,premult,alpha,quality,rotation;
} Request;
typedef int (*callback)(void);
#ifdef __arm__
_Static_assert(__builtin_offsetof(Surface,pixels)==56,"ARM Screen layout");
#endif

static Surface *wrap(void *ctx, Surface *s) {
    if (!ctx || !s || !s->pixels || ((unsigned long)s->pixels & 3) ||
        (s->format!=8 && s->format!=9) || !s->width || !s->height ||
        s->width>4096 || s->height>4096 || s->stride<s->width*4 ||
        s->stride>65536 || (s->stride & 3) || s->height*s->stride>s->bytes)
        return 0;
    return s;
}
static int inside(Surface *s, Rect r) {
    return r.x>=0 && r.y>=0 && r.w>0 && r.h>0 &&
        (U)r.x+(U)r.w<=s->width && (U)r.y+(U)r.h<=s->height;
}
static U *row(Surface *s,int y) { return s->pixels+y*(s->stride/4); }
static U blend(U src,U dst,U a) {
    if (a==255) return src;
    U out=0;
    for (int i=0;i<32;i+=8)
        out |= ((((src>>i)&255)*a+((dst>>i)&255)*(255-a)+127)/255)<<i;
    return out;
}
static int fill(void *ctx,Surface *s,int *box,U color,U alpha) {
    if (!wrap(ctx,s) || !box || alpha>255 || box[0]<0 || box[1]<0 ||
        box[2]<=box[0] || box[3]<=box[1] || (U)box[2]>s->width || (U)box[3]>s->height)
        return 22;
    for(int y=box[1];y<box[3];y++) {
        U *p=row(s,y);
        for(int x=box[0];x<box[2];x++) p[x]=blend(color,p[x],alpha);
    }
    return 0;
}
static int blit(void *ctx,Surface *src,Surface *dst,Request *r) {
    if (!wrap(ctx,src) || !wrap(ctx,dst) || !r ||
        !inside(src,r->src) || !inside(dst,r->dst) || (U)r->alpha>255) return 22;
    Rect a=r->src,b=r->dst;
    if (r->rotation || r->mode || a.w!=b.w || a.h!=b.h ||
        src->format!=dst->format || src->pixels==dst->pixels) return 48;
    for(int y=0;y<b.h;y++) {
        U *p=row(src,a.y+y)+a.x,*q=row(dst,b.y+y)+b.x;
        for(int x=0;x<b.w;x++) q[x]=blend(p[x],q[x],r->alpha);
    }
    return 0;
}
/* Test private memory only. Never draw a test pattern into a guest window. */
static int selftest(void *ctx) {
    U a[8]={0},b[8]={0};
    Surface src={.width=3,.height=2,.format=9,.bytes=32,.stride=16,.pixels=a};
    Surface dst=src;
    dst.pixels=b;
    int box[]={1,0,3,2};
    Request r={.src={1,0,2,2},.dst={0,0,2,2},.alpha=128};
    return !fill(ctx,&src,box,0xff00ff00,255) && !blit(ctx,&src,&dst,&r)
        && b[0]==0x80008000 && b[5]==b[0] && !b[2] && !a[3] && !a[4];
}
static int init(void **out) {
    static U ctx;
    *out=&ctx;
    if (!selftest(&ctx)) return -1;
    extern int puts(const char *);
    puts("MIBLAB-CPU-BLIT:PASS");
    return 0;
}
static int idle(void) { return 0; }
void win_blit_module_getfuncs(callback *table) {
    table[3]=(callback)init;
    table[4]=idle;
    table[5]=(callback)wrap;
    table[6]=idle;
    table[7]=(callback)fill;
    table[8]=(callback)blit;
    table[9]=table[10]=table[11]=idle;
}
