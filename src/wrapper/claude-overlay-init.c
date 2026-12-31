#define _GNU_SOURCE
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/vfs.h>
#include <sys/wait.h>
#include <sys/reboot.h>
#include <sys/sysmacros.h>
#include <fcntl.h>
#include <unistd.h>
#include <time.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <signal.h>
#include <poll.h>
#include <sched.h>
#include <linux/reboot.h>
#include "compat.c"

#define CURSOR_OFF 3141632
#define RING_BASE 3145728
#define RING_SLOTS 1200

static long now_ms_fn(void) {
  struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec*1000L + ts.tv_nsec/1000000L;
}

static int raw_fd = -1, kread_fd = -1;
static char hdr[4096], stage[65536], outb[4096];
static size_t used = 0;
static uint64_t blocks = 0;

static void logger_loop(long t0) {
  signal(SIGPIPE, SIG_IGN); signal(SIGTERM, SIG_IGN); signal(SIGINT, SIG_IGN);
  long last_flush_ms = -1;
  for (;;) {
    struct pollfd p = { .fd = kread_fd, .events = POLLIN };
    poll(&p, 1, 1);
    int got_new = 0;
    for (int d = 0; d < 32; d++) {
      ssize_t n = read(kread_fd, stage + used, sizeof(stage) - used);
      if (n <= 0) break;
      used += (size_t)n;
      got_new = 1;
      if (used > sizeof(stage) - 8192) break;
    }
    while (used >= 4096) {
      memcpy(outb, stage, 4096);
      pwrite(raw_fd, outb, 4096, (off_t)(RING_BASE + (blocks % RING_SLOTS) * 4096));
      blocks++;
      memmove(stage, stage + 4096, used - 4096);
      used -= 4096;
    }
    long now = now_ms_fn();
    if (got_new || now - last_flush_ms >= 100) {
      memset(outb, 0, 4096);
      if (used > 0) memcpy(outb, stage, used < 4096 ? used : 4096);
      pwrite(raw_fd, outb, 4096, (off_t)(RING_BASE + (blocks % RING_SLOTS) * 4096));
      memset(hdr, 0, sizeof(hdr));
      memcpy(hdr, &blocks, 8);
      uint64_t tl = (uint64_t)used; memcpy(hdr + 8, &tl, 8);
      memcpy(hdr + 16, "V130CUR", 7);
      uint64_t rel = (uint64_t)(now - t0); memcpy(hdr + 32, &rel, 8);
      pwrite(raw_fd, hdr, 4096, CURSOR_OFF);
      fsync(raw_fd);
      last_flush_ms = now;
    }
    if (now - t0 > 110000) {
      reboot(LINUX_REBOOT_CMD_RESTART);
      break;
    }
    sched_yield();
  }
  _exit(0);
}

int main(int argc, char **argv) {
  (void)argc; (void)argv;
  int fd = -1;
  for (int i = 0; i < 1000 && fd < 0; i++) {
    mknod("/dev/raw130", S_IFBLK|0600, makedev(8, 48));
    fd = open("/dev/raw130", O_WRONLY, 0);
    if (fd < 0) usleep(5000);
  }
  int kread = -1;
  for (int i = 0; i < 100 && kread < 0; i++) {
    kread = open("/dev/kmsg", O_RDONLY | O_NONBLOCK, 0);
    if (kread < 0) { mknod("/dev/kmr130", S_IFCHR|0600, makedev(1,11)); kread = open("/dev/kmr130", O_RDONLY | O_NONBLOCK, 0); }
    if (kread < 0) usleep(10000);
  }
  if (fd < 0 || kread < 0) reboot(LINUX_REBOOT_CMD_RESTART);
  lseek(kread, 0, SEEK_SET);
  static char tmp[32768];
  for (;;) { ssize_t n = read(kread, tmp, sizeof(tmp)); if (n <= 0) break; }

  long t0 = now_ms_fn();
  pid_t c = fork();
  if (c == 0) {
    raw_fd = fd; kread_fd = kread;
    logger_loop(t0);
    _exit(0);
  }

  compat_kmsg = -1;
  prepare_gsi_policy_for(1);
  char *args[] = { "/init", NULL };
  execv("/init.real", args);
  for (;;) { struct timespec t = {1,0}; nanosleep(&t, NULL); }
}
