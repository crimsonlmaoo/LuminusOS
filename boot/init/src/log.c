#include "hzos_init.h"

#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

static int log_fd = -1;

void hz_log_open(void) {
  int fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
  if (fd < 0) {
    // /dev is still empty when the kernel starts us. The node only has to exist for the open.
    if (mknod("/.hzos-kmsg", S_IFCHR | 0600, makedev(1, 11)) == 0) {
      fd = open("/.hzos-kmsg", O_WRONLY | O_CLOEXEC);
      unlink("/.hzos-kmsg");
    }
  }
  log_fd = fd >= 0 ? fd : STDERR_FILENO;
}

void hz_log(enum hz_level level, const char *event, const char *fmt, ...) {
  int saved = errno;
  char line[512];
  int n = snprintf(line, sizeof(line), "<%d>hzos-init: %s ", level, event);
  va_list ap;
  va_start(ap, fmt);
  int m = vsnprintf(line + n, sizeof(line) - n - 1, fmt, ap);
  va_end(ap);
  if (m > 0) n += m;
  if (n > (int)sizeof(line) - 2) n = sizeof(line) - 2;
  line[n++] = '\n';
  if (write(log_fd, line, n) < 0) { /* nowhere left to report it */ }
  errno = saved;
}
