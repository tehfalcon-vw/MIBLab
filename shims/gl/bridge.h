#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
static struct qemu_plugin_register *sp_reg, *ip_reg;
static FILE *calls;
static const char *funcs[] = {
#include "calls.h"
};
static void setregs(unsigned cpu, void *data) {
  GArray *regs = qemu_plugin_get_registers();
  for (unsigned i = 0; i < regs->len; i++) {
    qemu_plugin_reg_descriptor reg =
        g_array_index(regs, qemu_plugin_reg_descriptor, i);
    if (!strcmp(reg.name, "r13") || !strcmp(reg.name, "sp"))
      sp_reg = reg.handle;
    if (!strcmp(reg.name, "r12") || !strcmp(reg.name, "ip"))
      ip_reg = reg.handle;
  }
  g_array_free(regs, TRUE);
}
static unsigned regval(struct qemu_plugin_register *r) {
  if (!r)
    return 0;
  // Dispatch runs serially on the sole emulated CPU.
  static GByteArray *v;
  if (!v) v = g_byte_array_sized_new(16);
  g_byte_array_set_size(v,0);
  unsigned u =
      qemu_plugin_read_register(r, v) && v->len >= 4 ? *(unsigned *)v->data : 0;

  return u;
}
static int loadguest(unsigned addr, void *buf, unsigned size) {
  if (!addr || !buf || !size || size > 16777216 || size - 1 > UINT32_MAX - addr)
    return 0;
  static GByteArray *arr;
  if (!arr) arr = g_byte_array_sized_new(size);
  g_byte_array_set_size(arr,0);
  int ok = qemu_plugin_read_memory_vaddr(addr, arr, size) && arr->len == size;
  if (ok)
    memcpy(buf, arr->data, size);

  return ok;
}
static void putguest(unsigned addr, void *buf, unsigned len) {
  if (!addr || !buf || !len || len > 16777216 || len - 1 > UINT32_MAX - addr)
    return;
  GByteArray bytes = {(guint8 *)buf, len};
  if (!qemu_plugin_write_memory_vaddr(addr, &bytes))
    fprintf(calls, "write failed %08x %u\n", addr, len);
}
static void word(unsigned addr, unsigned value) { putguest(addr, &value, 4); }
#if LAB_LIVE
#include "input.h"
#endif
#include "host.h"
static void dispatch(unsigned cpu, void *data) {
  static unsigned count[256];
  unsigned tag = regval(ip_reg), id = tag & 65535;
#if LAB_AUDI
  if(tag==0x4d4200fd){
    uint64_t ns=clock_gettime_nsec_np(CLOCK_MONOTONIC);
    putguest(regval(sp_reg),&ns,sizeof ns);
    return;
  }
#endif
#if LAB_GL_ONLY && LAB_LIVE
  if (tag == 0x4d4200fc) {
    if (!events)
      event_init();
    unsigned busy = 0;
    if (events && events[RADIO_CHECKPOINT]) {
      unsigned epoch = events[VAULT_EPOCH], now = events[M3_TICKS];
      busy = pq_vault_busy(now, epoch, events[VAULT_BUSY]);
    }
    word(regval(sp_reg),busy);
    return;
  }
  if(tag==0x4d4200fe){
    struct stat flag;
    word(regval(sp_reg), !stat("dsi.ready", &flag));
    return;
  }
#elif LAB_LCD
  if(tag==0x4d4200fe){
    struct stat flag;
    unsigned phase = !stat("fm.ready",&flag) ? 2 : !stat("menu.ready",&flag) ? 1 : 0;
    word(regval(sp_reg),phase);
    return;
  }
#endif
#if LAB_LIVE
  if (tag == 0x4d4200ff) {
    unsigned sp = regval(sp_reg);
    word(sp, nextkey(sp));
    return;
  }
#endif
  if ((tag >> 16) != 0x4d42 || id >= G_N_ELEMENTS(funcs) || !funcs[id])
    return;
  unsigned sp = regval(sp_reg), a[12] = {0}, out = 0;
  if (!loadguest(sp, a, sizeof(a)))
    return;
  if (count[id]++ < 12) {
    fprintf(calls, "%s %x %x %x %x %x\n", funcs[id], a[0], a[1], a[2], a[3],
            a[4]);
    fflush(calls);
  }
  switch (id) {
  // TechniSat JSR231 and Harman JOGL import the wider EGL 1.4 API.
  // All handles refer to the same bounded ES2 test surface.
  case 14:
    out = 4;
    break;
  case 15:
  case 16:
  case 23:
  case 24:
  case 32:
  case 33:
  case 34:
    out = 1;
    break;
  case 17:
    word(a[3], 1);
    if (a[2])
      word(a[1], 2);
    out = 1;
    break;
  case 18:
    out = ctx ? 3 : 0;
    break;
  case 19:
    out = ctx ? 1 : 0;
    break;
  case 20:
    out = ctx ? 4 : 0;
    break;
  case 21:
    out = 0x30a0;
    break;
  case 28:
  case 30:
    switch (a[2]) {
    case 0x3057:
      word(a[3], LAB_WIDTH);
      break;
    case 0x3056:
      word(a[3], LAB_HEIGHT);
      break;
    case 0x3098:
      word(a[3], 2);
      break;
    case 0x3028:
      word(a[3], 8);
      break;
    default:
      word(a[3], 0);
    }
    out = 1;
    break;
  case 29: {
    char *s = a[1] == 0x3053   ? "MIBLab"
              : a[1] == 0x3054 ? "1.4"
              : a[1] == 0x308d ? "OpenGL_ES"
                               : "";
    putguest(a[2], s, strlen(s) + 1);
    out = a[2];
    break;
  }
  case 13:
  case 22:
  case 25:
  case 26:
  case 27:
  case 31:
    fprintf(calls, "unsupported %s\n", funcs[id]);
    break;
  case 10:
    out = ctx ? 1 : start();
    break;
  case 11:
    if (ctx) {
      capture();
      out = 1;
    }
    break;
  default:
    if (ctx && id >= 50)
      out = render(id, a);
    break;
  case 1:
  case 12:
    out = 1;
    break;
  case 2:
    word(a[4], 1);
    if (a[3])
      word(a[2], 2);
    out = 1;
    break;
  case 3:
    out = 3;
    break;
  case 4:
    out = 4;
    break;
  case 5:
    // The guest expects a window-capable ES2 config, backed by one pbuffer.
    switch (a[2]) {
    case 0x3020:
      word(a[3], 32);
      break; // buffer bits
    case 0x3025:
      word(a[3], 24);
      break; // depth bits
    case 0x3027:
    case 0x3034:
      word(a[3], 0x3038);
      break;
    case 0x302e:
      word(a[3], 9);
      break; // native format
    case 0x3031:
    case 0x3032:
      word(a[3], 0);
      break;
    case 0x3033:
      word(a[3], 5);
      break; // window and pbuffer
    case 0x3039:
      word(a[3], 0x308e);
      break; // RGB buffer
    case 0x3040:
    case 0x3042:
      word(a[3], 4);
      break;
    default:
      word(a[3], 8);
      break; // RGBA, stencil or virtual config ID
    }
    out = 1;
    break;
  case 6:
    out = 1;
    break;
  case 7:
    out = 0x3000;
    break;
  case 9:
    word(a[1], 1);
    word(a[2], 4);
    out = 1;
    break;
  }
  word(sp, out);
}
static void hook_gl(struct qemu_plugin_insn *ins) {
  unsigned op;
  if (qemu_plugin_insn_data(ins, &op, 4) == 4 && op == 0xe18cc00c)
    qemu_plugin_register_vcpu_insn_exec_cb(ins, dispatch, QEMU_PLUGIN_CB_R_REGS,
                                           NULL);
}
