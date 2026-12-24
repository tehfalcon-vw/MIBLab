static int stringin(U addr, char *s, U len) {
  while (len) {
    U n = 4096 - (addr & 4095);
    if (n > len)
      n = len;
    if (n > 128)
      n = 128;
    if (!loadguest(addr, s, n))
      return 0;
    if (memchr(s, 0, n))
      return 1;
    addr += n;
    s += n;
    len -= n;
  }
  return 0;
}
