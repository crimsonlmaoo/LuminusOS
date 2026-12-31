// HZOS first-stage boot shim. Runs as /init (PID 1) in the boot ramdisk, prepares the overlay
// worker described in ../README.md and then becomes the stock first-stage init.
#define _GNU_SOURCE
#include "hzos_init.h"

#include <errno.h>
#include <fcntl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <unistd.h>

// Return a procfs descriptor without leaving a mount behind: first-stage init moves every mount it
// finds into the new root and aborts if one of them has no directory there.
static int open_proc(void) {
  const char *dir = "/.hzos-proc";
  if (mkdir(dir, 0700) && errno != EEXIST) return -1;
  int fd = -1;
  if (mount("proc", dir, "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL) == 0) {
    fd = open(dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    int saved = errno;
    if (umount2(dir, MNT_DETACH)) hz_log(HZ_ERR, "proc.umount", "errno=%d", errno);
    errno = saved;
  }
  int saved = errno;
  rmdir(dir);
  errno = saved;
  return fd;
}

int main(int argc, char **argv) {
  (void)argc;
  hz_log_open();
  hz_log(HZ_INFO, "start", "pid=%d", getpid());

  int proc_fd = open_proc();
  if (proc_fd < 0) {
    hz_log(HZ_ERR, "proc.open", "errno=%d overlay=off", errno);
  } else {
    hz_config_load(HZ_CONFIG_PATH, proc_fd);
    hz_deadman_start(proc_fd, hz_config_int("deadman_sec"));
    if (hz_config_is("enabled", "1")) {
      hz_overlay_load(HZ_MANIFEST_PATH);
      if (hz_overlay_count()) hz_handoff_start(proc_fd);
    } else {
      hz_log(HZ_INFO, "overlay.skipped", "reason=disabled");
    }
  }

  argv[0] = "/init";
  execv(HZ_REAL_INIT, argv);
  hz_log(HZ_ERR, "exec", "path=%s errno=%d action=reboot", HZ_REAL_INIT, errno);
  // Under a temporary fastboot boot, a restart returns to the boot image on disk.
  sleep(3);
  reboot(RB_AUTOBOOT);
  return 1;
}
