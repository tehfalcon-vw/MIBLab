case 99:
case 100:
case 101:
case 102:
if (a[0] <= 512) {
  F(void, I, P)(a[0], v);
  putguest(a[1], v, 4 * a[0]);
}
break;
case 78:
case 79:
case 81:
case 83:
if (a[0] <= 512 && loadguest(a[1], v, 4 * a[0])) {
  if (LAB_AUDI && id==78)
    for (U i=0;i<a[0];i++) mirror(v[i],0,0,NULL,1);
  F(void, I, P)(a[0], v);
}
break;
case 115:
case 120:
case 109:
case 116:
case 122:
case 123:
F(void, U, U, P)(a[0], a[1], v);
word(a[2], *v);
break;
case 52:
case 107:
case 124: {
  char s[512] = {0};
  if (!stringin(a[id == 52 ? 2 : 1], s, sizeof s))
    return -1;
  if (id == 52)
    F(void, U, U, P)(a[0], a[1], s);
  else
    return F(I, U, P)(a[0], s);
  break;
}
case 148: {
  U ptr[32] = {0};
  I len[32] = {0};
  char *src[32] = {0};
  if (a[1] > 32 || !loadguest(a[2], ptr, 4 * a[1]))
    break;
  if (a[3] && !loadguest(a[3], len, 4 * a[1]))
    break;
  U i;
  for (i = 0; i < a[1]; i++) {
    if (len[i] > 131072)
      break;
    src[i] = calloc(1, 131073);
    if (a[3] && len[i] >= 0) {
      if (len[i] && !loadguest(ptr[i], src[i], len[i]))
        break;
    } else if (!stringin(ptr[i], src[i], 131073))
      break;
  }
  if (i == a[1])
    F(void, U, I, P, P)(a[0], a[1], src, NULL);
  for (i = 0; i < a[1]; i++)
    free(src[i]);
  break;
}
case 114:
case 117:
case 119: {
  if (a[1] > 65536)
    break;
  char *s = calloc(a[1] + 1, 1);
  F(void, U, I, P, P)(a[0], a[1], v, s);
  word(a[2], *v);
  putguest(a[3], s, a[1]);
  fprintf(calls, "info %.256s\n", s);
  free(s);
  break;
}
case 62:
case 63: {
  U n = a[id == 62 ? 1 : 2], addr = a[id == 62 ? 2 : 3];
  if (n > 16777216)
    break;
  P buf = addr ? malloc(n) : NULL;
  if (!addr || loadguest(addr, buf, n)) {
    if (LAB_AUDI && a[0]==0x8893)
      mirror(binding(0x8895),id==62 ? 0 : a[1],n,buf,id==62);
    if (id == 62)
      F(void, U, long, P, U)(a[0], n, buf, a[3]);
    else if (buf)
      F(void, U, long, long, P)(a[0], a[1], n, buf);
  }
  free(buf);
  break;
}
case 162:
case 164:
case 166:
case 168:
case 170:
case 172:
case 174:
case 176:
if (a[1] <= 128 && loadguest(a[2], v, 4 * a[1] * (1 + (id - 162) / 4)))
  F(void, I, I, P)(a[0], a[1], v);
break;
case 177:
case 178:
case 179:
if (a[1] <= 32 && loadguest(a[3], v, 4 * a[1] * (id - 175) * (id - 175)))
  F(void, I, I, U, P)(a[0], a[1], a[2], v);
break;
case 155:
case 160: {
  U w = a[id == 155 ? 3 : 4], h = a[id == 155 ? 4 : 5], fmt = a[6], type = a[7];
  if (w > 4096 || h > 4096)
    break;
  if (fmt != 0x1908 && fmt != 0x80e1 && fmt != 0x1907 && fmt != 0x190a &&
      fmt != 0x1909 && fmt != 0x1906) {
    fprintf(calls, "unsupported textureFormat_%x\n", fmt);
    break;
  }
  U channels = fmt == 0x1908 || fmt == 0x80e1 ? 4
               : fmt == 0x1907                ? 3
               : fmt == 0x190a                ? 2
                                              : 1;
  U bytes = type == 0x1401 ? channels : 2;
  if (type != 0x1401 && type != 0x8363 && type != 0x8033 && type != 0x8034)
    break;
  I align = 4;
  G(GetIntegerv, void, U, P)(0xcf5, &align);
  U stride = (bytes * w + align - 1) & ~(align - 1);
  U size = h ? (h - 1) * stride + w * bytes : 0;
  if (size > 16777216)
    break;
  P pixels = a[8] ? malloc(size) : NULL;
  if ((!a[8] && id == 155) || loadguest(a[8], pixels, size))
    F(void, U, I, I, I, I, I, U, U, P)(a[0], a[1], a[2], a[3], a[4], a[5], fmt,
                                       type, pixels);
  else
    fprintf(calls, "texture read failed %u\n", size);
  free(pixels);
  break;
}
case 104:
case 105: {
  if (a[2] > 65536)
    break;
  char *name = calloc(1, a[2] + 1);
  I len = 0, size = 0;
  U type = 0;
  F(void, U, U, I, P, P, P, P)(a[0], a[1], a[2], &len, &size, &type, name);
  word(a[3], len);
  word(a[4], size);
  word(a[5], type);
  putguest(a[6], name, a[2]);
  free(name);
  break;
}
