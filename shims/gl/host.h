#include <sys/stat.h>
// Stock JOGL requests 0x500 by 0x280 on MMX. Delphi uses 0x320 by 0x1e0.
#if LAB_AUDI
#define LAB_LIMIT 64
#define LAB_WIDTH 1024
#define LAB_HEIGHT 480
#elif LAB_MMX
#define LAB_LIMIT 64
#define LAB_WIDTH 1280
#define LAB_HEIGHT 640
#else
#define LAB_LIMIT 128
#define LAB_WIDTH 800
#define LAB_HEIGHT 480
#endif
typedef void *P;
typedef unsigned U;
typedef int I;
static P g, e, dpy, surface, ctx;
#define E(n, r, ...) ((r (*)(__VA_ARGS__))dlsym(e, "egl" #n))
// A single GL context and library live for the whole QEMU process.
#define G(n, r, ...) ((r (*)(__VA_ARGS__))({ static P symbol; if (!symbol) symbol=dlsym(g,"gl" #n); symbol; }))
static P entrypoints[G_N_ELEMENTS(funcs)];
// One ES2 pbuffer substitutes for the unavailable OMAP window surface.
// The SDK-free ARM wrappers never expose a guest pointer directly as host
// memory.
#ifndef LAB_ANGLE
#error "LAB_ANGLE must identify the installed ANGLE libraries"
#endif
static int make_context(void);
static int start(void) {
  const char *base = getenv("MIBLAB_ANGLE");
  if (!base || !*base) base = LAB_ANGLE;
  char *icd = g_build_filename(base, "vk_swiftshader_icd.json", NULL);
  char *gles = g_build_filename(base, "libGLESv2.dylib", NULL);
  char *egl = g_build_filename(base, "libEGL.dylib", NULL);
  setenv("VK_ICD_FILENAMES", icd, 1);
  g = dlopen(gles, RTLD_NOW | RTLD_LOCAL);
  e = dlopen(egl, RTLD_NOW | RTLD_LOCAL);
  g_free(icd);
  g_free(gles);
  g_free(egl);
  if (!g || !e)
    return 0;
  const char *required[] = {"eglGetProcAddress", "eglInitialize",
                            "eglChooseConfig",   "eglCreatePbufferSurface",
                            "eglCreateContext",  "eglMakeCurrent"};
  for (unsigned i = 0; i < G_N_ELEMENTS(required); i++)
    if (!dlsym(e, required[i]))
      return 0;
  for (unsigned i = 50; i < G_N_ELEMENTS(funcs); i++)
    if (funcs[i] && !(entrypoints[i]=dlsym(g, funcs[i]))) {
      fprintf(calls, "host library lacks %s\n", funcs[i]);
      return 0;
    }
  P (*platform)(I, P, P) = E(GetProcAddress, P, P)("eglGetPlatformDisplayEXT");
  if (!platform) return 0;
  I software[] = {0x3203, 0x3450, 0x3209, 0x3487, 0x3038};
  I *choices[] = {
#if LAB_MMX && LAB_LIVE
    // EGL_PLATFORM_ANGLE_TYPE_METAL_ANGLE on the two desktop MMX builds.
    (I[]){0x3203, 0x3489, 0x3038},
#endif
    software
  };
  for (unsigned attempt=0; attempt<G_N_ELEMENTS(choices); ++attempt) {
    dpy = platform(0x3202, NULL, choices[attempt]);
    if (!dpy || !E(Initialize, I, P, P, P)(dpy, NULL, NULL)) continue;
    if (make_context()) return 1;
    E(Terminate, I, P)(dpy);
    ctx = surface = dpy = NULL;
  }
  return 0;
}
static int make_context(void) {
  I ca[] = {0x3033, 1, 0x3040, 4,  0x3024, 8, 0x3023, 8, 0x3022, 8,
            0x3021, 8, 0x3025, 24, 0x3026, 8, 0x3038},
    n;
  P config;
  if (!E(ChooseConfig, I, P, P, P, I, P)(dpy, ca, &config, 1, &n) || !n)
    return 0;
  I sz[] = {0x3057, LAB_WIDTH, 0x3056, LAB_HEIGHT, 0x3038},
    version[] = {0x3098, 2, 0x3038};
  surface = E(CreatePbufferSurface, P, P, P, P)(dpy, config, sz);
  ctx = E(CreateContext, P, P, P, P, P)(dpy, config, NULL, version);
  if (!ctx || !surface ||
      !E(MakeCurrent, I, P, P, P, P)(dpy, surface, surface, ctx)) {
    ctx = NULL;
    return 0;
  }
  fprintf(calls, "renderer %s\n", G(GetString, char *, U)(0x1f01));
  return 1;
}
static void capture(void) {
#if LAB_LCD
  if (!first_swap)
    first_swap = clock_gettime_nsec_np(CLOCK_MONOTONIC);
#endif
  static unsigned char rgba[LAB_HEIGHT][LAB_WIDTH][4], old[sizeof rgba];
  static U frame, saved;
  G(ReadPixels, void, I, I, I, I, U, U, P)(0, 0, LAB_WIDTH, LAB_HEIGHT, 0x1908,
                                           0x1401, rgba);
  if (!frame || memcmp(old, rgba, sizeof rgba)) {
#if LAB_AUDI && LAB_LIVE
    audi_focus(rgba);
#endif
    char name[80];
    snprintf(name, sizeof name, "../frame-%05u.rgba", saved < LAB_LIMIT ? saved : LAB_LIMIT);
    // Publish only complete readbacks. Live readers may consume the last
    // slot while subsequent swaps reuse it.
    FILE *f = fopen("swap.tmp", "wb");
    if (!f)
      return;
#if LAB_MMX && LAB_LIVE
    // Batch scanlines so the vCPU issues fewer synchronous writes.
    static char output[256*1024];
    setvbuf(f,output,_IOFBF,sizeof output);
#endif
    int ok = 1;
    for (int j = LAB_HEIGHT - 1; j >= 0 && ok; --j)
      ok = fwrite(rgba[j], 1, sizeof rgba[j], f) == sizeof rgba[j];
    if (fclose(f) || !ok || rename("swap.tmp", name)) {
      fprintf(calls, "failed to publish frame %u\n", frame);
      return;
    }
    unsigned offset=characters;
#if LAB_GL_ONLY
    struct stat console;
    if(stat("../console.txt",&console)==0) offset=(unsigned)console.st_size;
#endif
    fprintf(calls, "frame %u capture %u uart %u\n", frame, saved++, offset);
    fflush(calls);
    memcpy(old, rgba, sizeof rgba);
  }
  frame++;
}
#define F(r, ...) ((r (*)(__VA_ARGS__))fn)
#include "draw.h"
#include "strings_guest.h"
#if LAB_AUDI
#include "audi_materials.h"
#endif
static U render(U id, U *a) {
#if LAB_AUDI
  if(id==147){audi_binary(a);return 0;}
#endif
  P fn = entrypoints[id];
  if (!fn)
    return 0;
  float b[12];
  memcpy(b, a, sizeof b);
  I v[512] = {0};
  switch (id) {
  case 190:
  case 90:
  case 91:
    draw(id, a);
    break;
  case 111:
  case 113: {
    U n = a[0] == 0x846e || a[0] == 0x846d || a[0] == 0xd3a ? 2
          : a[0] == 0xba2 || a[0] == 0xc10                  ? 4
                                                            : 1;
    if (a[0] == 0x86a3) {
      n = binding(0x86a2);
      if (n > 512)
        return 0;
    }
    F(void, U, P)(a[0], v);
    putguest(a[1], v, 4 * n);
    break;
  }
  case 121: {
    char *s = a[0] == 0x1f03 ? "" : F(char *, U)(a[0]);
    if (!s || strlen(s) >= 4096)
      return 0;
    putguest(a[1], s, strlen(s) + 1);
    return a[1];
  }
  case 69:
    F(void, U, U, U, U)(a[0], a[1], a[2], a[3]);
    break;
#include "extra.h"
#include "pointers.h"
  default:
    fprintf(calls, "unsupported %s\n", funcs[id]);
  }
  return 0;
}
