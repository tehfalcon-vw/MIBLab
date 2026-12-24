static I binding(U what) {
  I value = 0;
  G(GetIntegerv, void, U, P)(what, &value);
  return value;
}
// Kanzi mixes guest vertex arrays with host element buffers. Mirror
// small index buffers to determine the span of guest vertices to copy.
static struct elements { U id, size; unsigned char *bytes; } elements[16];
static void mirror(U id, U offset, U n, P data, int reset) {
  struct elements *b=&elements[id%16];
  if (!id) return;
  if (reset) {
    free(b->bytes);
    b->bytes=n && n<=2097152 ? calloc(1,n) : NULL;
    b->id=id;
    b->size=n;
  }
  if (b->id==id && b->bytes && data && offset<=b->size && n<=b->size-offset)
    memcpy(b->bytes+offset,data,n);
}
static void draw(U id, U *a) {
  static struct attrib {
    U format[6];
    P data;
  } attr[32];
  if (id == 190) {
    if (a[0] >= 32 || a[1] < 1 || a[1] > 4 || a[4] > 4096)
      return;
    struct attrib *t = &attr[a[0]];
    if (binding(0x8894)) {
      G(VertexAttribPointer, void, U, I, U, U, I, P)(a[0], a[1], a[2], a[3],
                                                     a[4], (P)(uintptr_t)a[5]);
      t->format[5] = 0;
    } else
      memcpy(t->format, a, sizeof t->format);
    return;
  }
  int indexed=0;
  U count = a[id == 90 ? 2 : 1], n = count;
  if (count > 1048576 || !count)
    return;
  P indices = NULL;
  int ebo = binding(0x8895);
  if (id == 90) {
    if (a[1] > 1048576)
      return;
    n += a[1];
  } else if (!ebo) {
    U size = a[2] == 0x1401 ? 1 : a[2] == 0x1403 ? 2 : 0;
    if (!size)
      return;
    indices = malloc(count * size);
    if (!loadguest(a[3], indices, count * size))
      goto done;
    n = 0;
    for (U i = 0; i < count; i++) {
      U j = size == 1 ? ((unsigned char *)indices)[i]
                      : ((unsigned short *)indices)[i];
      if (j >= n)
        n = j + 1;
    }
  }
  for (U i = 0; i < 32; i++) {
    struct attrib *t = &attr[i];
    U *f = t->format;
    if (!f[5])
      continue;
    I enabled = 0;
    G(GetVertexAttribiv, void, U, U, P)(i, 0x8622, &enabled);
    if (!enabled)
      continue;
    if (id == 91 && ebo && !indexed) {
      struct elements *b=&elements[ebo%16];
      U step=a[2]==0x1401 ? 1 : a[2]==0x1403 ? 2 : 0;
      if (b->id!=(U)ebo || !b->bytes || !step || a[3]>b->size ||
          count*step>b->size-a[3]) {
        fprintf(calls,"unavailable element buffer %d\n",ebo);
        goto done;
      }
      n=0;
      for (U k=0;k<count;k++) {
        U j=0;
        memcpy(&j,b->bytes+a[3]+k*step,step);
        if (j>=n) n=j+1;
      }
      indexed=1;
    }
    U size = f[1] * (f[2] <= 0x1401 ? 1 : f[2] <= 0x1403 ? 2 : 4);
    uint64_t bytes = (n - 1ULL) * (f[4] ? f[4] : size) + size;
    if (bytes > 16777216)
      goto done;
    P buf = malloc(bytes);
    if (!loadguest(f[5], buf, bytes)) {
      free(buf);
      goto done;
    }
    I vbo = binding(0x8894);
    G(BindBuffer, void, U, U)(0x8892, 0);
    G(VertexAttribPointer, void, U, I, U, U, I, P)(i, f[1], f[2], f[3], f[4],
                                                   buf);
    G(BindBuffer, void, U, U)(0x8892, vbo);
    free(t->data);
    t->data = buf;
  }
  if (id == 90)
    G(DrawArrays, void, U, I, I)(a[0], a[1], count);
  else
    G(DrawElements, void, U, I, U, P)(a[0], count, a[2],
                                      ebo ? (P)(uintptr_t)a[3] : indices);
done:
  free(indices);
}
