#include <time.h>
#include <stdio.h>
#include <glib.h>
#include <qemu-plugin.h>
QEMU_PLUGIN_EXPORT int qemu_plugin_version=QEMU_PLUGIN_VERSION;
static FILE *uart,*mmio;
static unsigned count, characters, dss_count;
static void mem(unsigned cpu,qemu_plugin_meminfo_t mi,uint64_t a,void *pc){
    struct qemu_plugin_hwaddr *ha=qemu_plugin_get_hwaddr(mi,a);
    if (ha) a=qemu_plugin_hwaddr_phys_addr(ha);
    if(a<0x40000000 || a>=0x80000000) return;
    qemu_plugin_mem_value value=qemu_plugin_mem_get_value(mi);
    unsigned v=value.data.u32; /* low byte first on this little-endian host */
    int w=qemu_plugin_mem_is_store(mi);
    /* Delphi libTSD samples TIMER3 high/low/high. Update the 20 MHz
       pair on a high read. 8x host time is a lab approximation. */
    if (LAB_LCD && !w && a==0x4803404c) {
        static uint64_t start;
        uint64_t now=clock_gettime_nsec_np(CLOCK_MONOTONIC);
        if(!start)start=now;
        uint64_t ticks=(now-start)*8/50;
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
    if(a==0x48020000 && w && characters++ < 1048576){ fputc(v&255,uart);fflush(uart); }
    if(a!=0x48020014 && a!=0x48020000 && count++<2000)
        fprintf(mmio,"%p %c %08x %08x\n",pc,w?'W':'R',(unsigned)a,v);
}
static void trans(struct qemu_plugin_tb *tb,void *u){
    for(size_t i=0;i<qemu_plugin_tb_n_insns(tb);i++){
        struct qemu_plugin_insn *ins=qemu_plugin_tb_get_insn(tb,i);
        qemu_plugin_register_vcpu_mem_cb(ins,mem,QEMU_PLUGIN_CB_NO_REGS,QEMU_PLUGIN_MEM_RW,(void*)qemu_plugin_insn_vaddr(ins));
    }
}
QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id,const qemu_info_t *info,int argc,char **argv){
    uart=fopen("uart.log","wb");mmio=fopen("mmio.log","w");
    if(!uart||!mmio)return -1;
    qemu_plugin_register_vcpu_tb_trans_cb(id,trans,NULL);
    return 0;
}
