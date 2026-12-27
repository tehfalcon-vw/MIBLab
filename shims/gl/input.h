/* Single pending physical key or TxxxxYYYYxxxxYYYY gesture in the disposable result directory. */
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#if LAB_AUDI
#include "audi_input.h"
#endif
#if LAB_GL_ONLY
#include <stdbool.h>
#include "../pq_events.h"

// A quit request is polled by the regular guest input loop. Leave it
// queued while the native radio is still writing the selected station.
// No foreground input or watchdog handler blocks inside this callback.
static bool pq_defer_quit(void) {
  if (!events)
    event_init();
  if (!events || !events[RADIO_CHECKPOINT] || !events[RADIO_PENDING])
    return false;
  int marker = open("../pq-radio-saving", O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
  if (marker >= 0) {
    close(marker);
    fprintf(calls, "PQ waiting for radio save tick=%u\n", events[M3_TICKS]);
    fflush(calls);
  }
  return true;
}

// PersMaster normally flushes every 5 seconds. With no motor state,
// after a ten minute cold-start window only its 764 s timer remains.
// Ask J9 for a normal DSI flush only on a pending quit with a stale
// clock. It must still complete in the guest and pass the disk checks.
static unsigned pq_drain_radio(void) {
  static unsigned requested, attempts;
  unsigned epoch = events[VAULT_EPOCH], now = events[M3_TICKS];
  if (!epoch || events[VAULT_BUSY] || now - epoch < 12000 ||
      (requested && now - requested < 12000) || attempts >= 4)
    return 0;
  requested = now;
  ++attempts;
  fprintf(calls, "PQ request DSI flush tick=%u epoch=%u\n", now, epoch);
  fflush(calls);
  return 96; // 97 indicates a failed touch packet in labkey.c
}
#endif
static unsigned nextkey(unsigned sp) {
  static int ready;
  if (!ready) {
    int fd = open("../live.ready", O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (fd < 0)
      return 0;
    dprintf(fd, "%ld\n", (long)getpid());
    close(fd);
    ready = 1;
  }
  // Guest supplies a bounded scratch buffer, never a host pathname.
  int pending = open("media.packet", O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
  if (pending >= 0) {
    static unsigned char packet[65536];
    ssize_t count = read(pending,packet,sizeof packet);
    close(pending);
    if (count > 0 && unlink("media.packet") == 0) {
      if (packet[0] == 40) {
        unsigned addr;
        if (!loadguest(sp+4,&addr,4) || count < 2) return 41;
        putguest(addr,packet+1,count-1);
        word(sp+4,count-1);
      }
      return packet[0];
    }
  }
  int fd = open("../key.txt", O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
  if (fd < 0)
    return 0;
  struct stat st;
  char buf[20];
  ssize_t n = fstat(fd, &st) == 0 && S_ISREG(st.st_mode)
                  ? read(fd, buf, sizeof(buf))
                  : -1;
  close(fd);
  if (n > 0 && buf[n - 1] == '\n')
    n--;
#if LAB_GL_ONLY
  if (n == 4 && !memcmp(buf, "quit", 4) && pq_defer_quit())
    return pq_drain_radio();
#endif
  if (unlink("../key.txt") != 0)
    return 0;
  unsigned key = 0;
  if (n == 17 && (buf[0] == 'T' || buf[0] == 'H')) {
    unsigned point[4] = {0};
    for (int i=0; i<16; ++i) {
      unsigned digit = buf[i+1] - '0';
      if (digit > 9) return 0;
      point[i/4] = point[i/4]*10 + digit;
    }
    for (int i=0; i<4; ++i)
      if (point[i] >= (i%2 ? (LAB_AUDI ? 480 : LAB_MMX ? 640 : 480) : (LAB_AUDI ? 1024 : LAB_MMX ? 1280 : 800))) return 0;
    fprintf(calls,"touch %u %u %u %u\n",point[0],point[1],point[2],point[3]);
#if LAB_AUDI
    audi_tap(point);
#endif
#if !LAB_AUDI
    if (buf[0] == 'H') {
      if (point[0]!=point[2] || point[1]!=point[3]) return 0;
      point[0] |= 0x8000;
    }
#endif
    word(sp+4,(point[0]<<16)|point[1]);
    word(sp+8,(point[2]<<16)|point[3]);
    key = 98;
  } else if (n == 4 && !memcmp(buf, "quit", 4)) {
    unlink("../live.ready");
    key = 99;
  } else if (n == 1 && buf[0] >= '1' && buf[0] <= '9') {
    key = buf[0] - '0';
  } else if (n == 2 && buf[0] == '1' &&
             ((buf[1] >= '0' && buf[1] <= '6') || buf[1] == '9')) {
    key = 10 + buf[1] - '0';
  } else if (n == 2 && buf[0] == '2' && buf[1] >= '0' && buf[1] <= '2') {
    key = 20 + buf[1] - '0';
  }
  fprintf(calls, "live key %u\n", key);
  fflush(calls);
  return key;
}
