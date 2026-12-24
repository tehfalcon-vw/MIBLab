#include <time.h>
#include <stdio.h>
#include <glib.h>
#include <qemu-plugin.h>
QEMU_PLUGIN_EXPORT int qemu_plugin_version=QEMU_PLUGIN_VERSION;
static FILE *uart,*mmio;
static unsigned count, characters, dss_count;
#if LAB_GL && LAB_LCD
static uint64_t first_swap;
#endif
static void mem(unsigned cpu,qemu_plugin_meminfo_t mi,uint64_t a,void *pc){
    struct qemu_plugin_hwaddr *ha=qemu_plugin_get_hwaddr(mi,a);
    if (ha) a=qemu_plugin_hwaddr_phys_addr(ha);
    if(a<0x40000000 || a>=0x80000000) return;
    qemu_plugin_mem_value value=qemu_plugin_mem_get_value(mi);
    unsigned v=value.data.u32; /* low byte first on this little-endian host */
    int w=qemu_plugin_mem_is_store(mi);
#if LAB_MMX
    /* Tegra ClockCycles reads high/low/high. The guest doubles this counter
       on one CPU. Supply 3.25 MHz from host monotonic nanoseconds for
       a 6.5 MHz guest ClockCycles as reported by pidin syspage=qtime. */
    if(!w && a==0x50040204){
        static uint64_t start;
        uint64_t now=clock_gettime_nsec_np(CLOCK_MONOTONIC);
        if(!start)start=now;
        uint64_t ticks=(now-start)*13/4000;
        GByteArray bytes={(guint8*)&ticks,8};
        qemu_plugin_write_memory_hwaddr(0x50040200,&bytes);
    }
    if(w && a==0x5004377c){
        unsigned zero=0;
        GByteArray bytes={(guint8*)&zero,4};
        qemu_plugin_write_memory_hwaddr(a,&bytes);
    }
    if(a==0x70006300 && w && characters++ < 4194304){ fputc(v&255,uart);fflush(uart); }
#endif
#if LAB_RCC
    /* J5 startup waits for both USB reset bits to self-clear. */
    if(w && (a==0x47401014 || a==0x47401814) && (v&1)){
        unsigned control=v&~1u;
        GByteArray bytes={(guint8*)&control,4};
        qemu_plugin_write_memory_hwaddr(a,&bytes);
    }
#endif
    /* Delphi libTSD samples TIMER3 high/low/high. Update the 20 MHz
       pair on a high read. 8x host time is a lab approximation. */
    if (LAB_LCD && !w && a==0x4803404c) {
        static uint64_t start;
        uint64_t now=clock_gettime_nsec_np(CLOCK_MONOTONIC);
        if(!start)start=now;
        uint64_t ticks=(now-start)*8/50;
#if LAB_GL && LAB_LCD
        // Retain monotonic ticks while allowing a slow software draw to
        // finish before the ASL 2 s long-press timer expires.
        // Use real time during initial J9 launch. At 8x the first-screen
        // watchdog fires while software rendering is still initializing.
        ticks=(now-start)/50;
        if(first_swap && start < first_swap)
            ticks=((first_swap-start)+(now-first_swap)*2)/50;
#endif
        unsigned low=ticks, high=ticks>>32;
        GByteArray lo={(guint8*)&low,4},hi={(guint8*)&high,4};
        qemu_plugin_write_memory_hwaddr(0x4803403c,&lo);
        qemu_plugin_write_memory_hwaddr(0x4803404c,&hi);
    }
    /* Acknowledge LCD1 GO immediately, without simulating frame timing. */
    if(LAB_LCD && w && a==0x58001040 && (v&32)){
        unsigned control=v&~32u;
        GByteArray bytes={(guint8*)&control,4};
        qemu_plugin_write_memory_hwaddr(a,&bytes);
    }
    if(a>=0x58000000 && a<0x59000000 && dss_count++<2048)
        fprintf(mmio,"DSS %p %c %08x %08x\n",pc,w?'W':'R',(unsigned)a,v);
#if LAB_LIVE
    const unsigned limit=32u*1024*1024;
#else
    const unsigned limit=1048576;
#endif
    if(a==0x48020000 && w && characters++ < limit){ fputc(v&255,uart);fflush(uart); }
    if(a!=0x48020014 && a!=0x48020000 && count++<2000)
        fprintf(mmio,"%p %c %08x %08x\n",pc,w?'W':'R',(unsigned)a,v);
}
#if LAB_MMX
static struct qemu_plugin_register *r1;
static void init_regs(unsigned cpu,void *data){
    GArray *regs=qemu_plugin_get_registers();
    for(unsigned i=0;i<regs->len;i++){
        qemu_plugin_reg_descriptor reg=g_array_index(regs,qemu_plugin_reg_descriptor,i);
        if(!g_strcmp0(reg.name,"r1"))r1=reg.handle;
    }
    g_array_free(regs,TRUE);
}
static void debug_char(unsigned cpu,void *data){
    if(!r1 || characters++>=4194304)return;
    GByteArray *buf=g_byte_array_new();
    if(qemu_plugin_read_register(r1,buf) && buf->len){
        fputc(buf->data[0],uart);
        fflush(uart);
    }
    g_byte_array_unref(buf);
}
#endif
#if LAB_GL
#include "gl/bridge.h"
#endif
static void trans(struct qemu_plugin_tb *tb,void *u){
    for(size_t i=0;i<qemu_plugin_tb_n_insns(tb);i++){
        struct qemu_plugin_insn *ins=qemu_plugin_tb_get_insn(tb,i);
#if LAB_MMX
        uint64_t pc=qemu_plugin_insn_vaddr(ins);
#if LAB_AUDI
        if(pc==0xfe08deb0 || pc==0xfe08debc)
#else
        if(pc==0xfe05c6a8 || pc==0xfe05c6b4)
#endif
            qemu_plugin_register_vcpu_insn_exec_cb(ins,debug_char,QEMU_PLUGIN_CB_R_REGS,NULL);
#endif
#if LAB_GL
        hook_gl(ins);
#endif
#if !LAB_GL_ONLY
#if LAB_LIVE && (LAB_MMX || LAB_LCD)
        // Single-vCPU desktop builds only. Avoid a host callback on every
        // J9 heap access. Keep early startup, kernel and UART driver pages.
        // mem() still checks the translated physical address before acting.
        uint64_t site=qemu_plugin_insn_vaddr(ins);
#if LAB_MMX
        // MMX P3659 and K3345 use the same startup, Tegra timer
        // and serial driver pages. Other kernel loads need no callbacks.
        switch (site >> 12) {
            case 0x80a01: case 0xfc405: case 0x102: case 0x103: break;
            default: continue;
        }
#else
        int system_site=site>=0xfc000000 || (site>=0x100000 && site<0x110000);
        // Delphi TIMER3 reads use LDR r1,[r1] in statically linked libTSD.
        // Shared libraries also contain the DSS GO stores and timer reads.
        if (!system_site && !(site>=0x88000000 && site<0x88800000)
            && !(site>=0x78000000 && site<0x79000000)) {
            unsigned opcode;
            if(qemu_plugin_insn_data(ins,&opcode,4)!=4 || opcode!=0xe5911000) continue;
        }
#endif
#endif
        qemu_plugin_register_vcpu_mem_cb(ins,mem,QEMU_PLUGIN_CB_NO_REGS,QEMU_PLUGIN_MEM_RW,(void*)qemu_plugin_insn_vaddr(ins));
#endif
    }
}
QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id,const qemu_info_t *info,int argc,char **argv){
    uart=fopen("uart.log","wb");mmio=fopen("mmio.log","w");
    if(!uart||!mmio)return -1;
#if LAB_MMX
    qemu_plugin_register_vcpu_init_cb(id,init_regs,NULL);
#endif
#if LAB_GL
    calls=fopen("../calls.log","w");
    if(!calls)return -1;
    qemu_plugin_register_vcpu_init_cb(id,setregs,NULL);
#endif
    qemu_plugin_register_vcpu_tb_trans_cb(id,trans,NULL);
    return 0;
}
