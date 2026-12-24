/* QNX Harman libjogl.so kdInit (0xbb48), kdWindowCreate (0xba28)
 * and kdWindowDestroy (0xb9bc). Replace only the NVIDIA display_init
 * layer. EGL uses opaque handles and owns the actual offscreen surface.
 * Use the actual HMI viewport (glViewport 0 0 0x500 0x280).
 */
int display_init(int *width, int *height) {
    if (width) *width=LAB_AUDI ? 1024 : 1280;
    if (height) *height=LAB_AUDI ? 480 : 640;
    return 1;
}
int display_create_window(int display,int config,int width,int height,
                          int flags,unsigned *window,unsigned *native) {
    if (!window || !native) return 0;
    *window=1;
    *native=1;
    return 1;
}
int display_destroy_window(void) { return 1; }
int display_deinit(void) { return 1; }
int display_get_resolution(int *w,int *h) { return display_init(w,h); }
