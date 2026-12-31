// Runs the overlay in the gap between first-stage init switching root and second-stage setup.
//
// First-stage init mounts the partitions, switches root and then execs /system/bin/init, which
// compiles SELinux policy and reads the rc files. The overlay has to land between those two
// points. The legacy wrapper polled for the new root and raced that exec. Here the worker traces
// PID 1 with PTRACE_O_TRACEEXEC, so the kernel holds PID 1 at the exec until the overlay is done.
//
// Both modes fail open. If the worker exits or is killed, the kernel detaches it and PID 1 carries
// on, so the worst case is a boot without the overlay.
#define _GNU_SOURCE
#include "hzos_init.h"

#include <errno.h>
#include <fcntl.h>
#include <linux/ptrace.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ptrace.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define READY_TIMEOUT_MS 3000
#define DM_MAX_DEPTH 4

static pid_t init_pid;
static int proc_dir = -1;
static struct stat ramdisk_root;

static void sleep_ms(int ms) {
  struct timespec t = {ms / 1000, (ms % 1000) * 1000000L};
  nanosleep(&t, NULL);
}

// The descriptor is only worth keeping if PID 1 has left the ramdisk.
static int open_new_root(void) {
  char path[32];
  snprintf(path, sizeof(path), "%d/root", init_pid);
  int fd = openat(proc_dir, path, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
  if (fd < 0) return -1;
  struct stat st;
  if (!fstat(fd, &st) && (st.st_dev != ramdisk_root.st_dev || st.st_ino != ramdisk_root.st_ino))
    return fd;
  close(fd);
  return -1;
}

static bool listed(const char *list, const char *name) {
  size_t len = strlen(name);
  for (const char *p = list; *p;) {
    size_t n = strcspn(p, ",");
    if (n == len && !memcmp(p, name, n)) return true;
    p += n + (p[n] == ',');
  }
  return false;
}

// Look for an allowed device-mapper name at `dir` in sysfs or in the devices stacked below it
// (dm-verity sits on top of the logical partition).
static bool dm_allowed(int root, const char *dir, const char *list, int depth, char *name,
                       size_t cap) {
  char path[256];
  snprintf(path, sizeof(path), "%s/dm/name", dir);
  int fd = openat(root, path, O_RDONLY | O_CLOEXEC);
  if (fd < 0) return false;
  char current[128];
  ssize_t n = read(fd, current, sizeof(current) - 1);
  close(fd);
  if (n <= 0) return false;
  current[n] = 0;
  current[strcspn(current, "\n")] = 0;
  if (!*name || listed(list, current)) snprintf(name, cap, "%s", current);
  if (listed(list, current)) return true;
  for (int i = 0; depth < DM_MAX_DEPTH && i < 64; i++) {
    snprintf(path, sizeof(path), "%s/slaves/dm-%d", dir, i);
    if (!faccessat(root, path, F_OK, 0) && dm_allowed(root, path, list, depth + 1, name, cap))
      return true;
  }
  return false;
}

// Without DSU the same boot image starts Meta's own system. That must come up untouched, so the
// overlay only applies to a root that sits on an explicitly listed device.
static bool root_allowed(int root, char *name, size_t cap) {
  const char *list = hz_config_get("target_dm");
  *name = 0;
  if (!strcmp(list, "*")) {
    snprintf(name, cap, "any");
    return true;
  }
  struct stat st;
  if (fstat(root, &st)) return false;
  char dir[64];
  snprintf(dir, sizeof(dir), "sys/dev/block/%u:%u", major(st.st_dev), minor(st.st_dev));
  return dm_allowed(root, dir, list, 0, name, cap);
}

static int enter_root(int root) {
  char path[32];
  struct stat theirs, ours;
  snprintf(path, sizeof(path), "%d/ns/mnt", init_pid);
  int ns = openat(proc_dir, path, O_RDONLY | O_CLOEXEC);
  int self = openat(proc_dir, "self/ns/mnt", O_RDONLY | O_CLOEXEC);
  int err = 0;
  if (ns < 0 || self < 0 || fstat(ns, &theirs) || fstat(self, &ours)) err = errno;
  else if (theirs.st_ino != ours.st_ino && setns(ns, CLONE_NEWNS)) err = errno;
  if (ns >= 0) close(ns);
  if (self >= 0) close(self);
  if (err) return err;
  return fchdir(root) || chroot(".") || chdir("/") ? errno : 0;
}

static void write_status(const char *result, const char *dm, const struct hz_result *counts) {
  int fd = open(HZ_STATUS_PATH, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
  if (fd < 0) return;
  dprintf(fd, "result=%s\nroot_dm=%s\nops_ok=%d\nops_skipped=%d\nops_failed=%d\n", result, dm,
          counts->ok, counts->skipped, counts->failed);
  hz_config_dump(fd);
  close(fd);
}

static void overlay_root(int root) {
  char dm[128];
  if (!root_allowed(root, dm, sizeof(dm))) {
    hz_log(HZ_INFO, "overlay.skipped", "reason=root_not_listed root_dm=%s target_dm=%s",
           *dm ? dm : "none", hz_config_get("target_dm"));
    return;
  }
  int err = enter_root(root);
  if (err) {
    hz_log(HZ_ERR, "overlay.enter", "errno=%d", err);
    return;
  }
  struct hz_result r = hz_overlay_apply();
  const char *result = r.failed ? "partial" : "applied";
  hz_log(r.failed ? HZ_ERR : HZ_INFO, "overlay.done",
         "result=%s root_dm=%s ok=%d skipped=%d failed=%d", result, dm, r.ok, r.skipped, r.failed);
  write_status(result, dm, &r);
}

static void trace_until_new_root(void) {
  for (;;) {
    int status;
    if (waitpid(init_pid, &status, __WALL) < 0) {
      if (errno == EINTR) continue;
      hz_log(HZ_ERR, "handoff.wait", "errno=%d", errno);
      return;
    }
    if (!WIFSTOPPED(status)) return;
    int event = status >> 16, sig = WSTOPSIG(status);
    if (event == PTRACE_EVENT_EXEC) {
      int root = open_new_root();
      if (root >= 0) {
        overlay_root(root);
        ptrace(PTRACE_DETACH, init_pid, 0, 0);
        return;
      }
      sig = 0;  // our own exec of /init.real, still in the ramdisk
    } else if (event == PTRACE_EVENT_STOP) {
      if (sig != SIGTRAP) {  // a real group stop: leave it stopped but keep listening
        ptrace(PTRACE_LISTEN, init_pid, 0, 0);
        continue;
      }
      sig = 0;
    }
    if (ptrace(PTRACE_CONT, init_pid, 0, (void *)(long)sig)) {
      hz_log(HZ_ERR, "handoff.cont", "errno=%d", errno);
      return;
    }
  }
}

static bool has(int root, const char *path) { return !faccessat(root, path, F_OK, 0); }

// The legacy method. It works in practice but can lose the race on a slow boot.
static void poll_until_new_root(void) {
  for (;; sleep_ms(1)) {
    int root = open_new_root();
    if (root < 0) continue;
    // Root switches as soon as /system is mounted; vendor and odm follow.
    if (has(root, "vendor/etc/selinux") && has(root, "odm/etc/selinux")) {
      overlay_root(root);
      return;
    }
    close(root);
  }
}

static void on_timeout(int sig) {
  (void)sig;
  hz_log(HZ_ERR, "handoff.timeout", "overlay_timeout_ms=%s", hz_config_get("overlay_timeout_ms"));
  _exit(1);
}

static void arm_timeout(void) {
  int ms = hz_config_int("overlay_timeout_ms");
  signal(SIGALRM, on_timeout);
  alarm((ms + 999) / 1000);
}

void hz_handoff_start(int proc_fd) {
  int ready[2];
  proc_dir = proc_fd;
  init_pid = getpid();
  if (stat("/", &ramdisk_root) || pipe2(ready, O_CLOEXEC)) {
    hz_log(HZ_ERR, "handoff.setup", "errno=%d", errno);
    return;
  }
  pid_t worker = fork();
  if (worker < 0) hz_log(HZ_ERR, "handoff.fork", "errno=%d", errno);
  if (worker == 0) {
    bool trace = hz_config_is("handoff", "trace");
    if (trace && ptrace(PTRACE_SEIZE, init_pid, 0, (void *)PTRACE_O_TRACEEXEC)) {
      hz_log(HZ_WARN, "handoff.seize", "errno=%d fallback=poll", errno);
      trace = false;
    }
    arm_timeout();
    hz_log(HZ_INFO, "handoff.ready", "mode=%s", trace ? "trace" : "poll");
    close(ready[0]);
    close(ready[1]);  // end of file tells PID 1 that it can exec
    if (trace) trace_until_new_root();
    else poll_until_new_root();
    _exit(0);
  }
  close(ready[1]);
  struct pollfd p = {.fd = ready[0], .events = POLLIN};
  int rc;
  do rc = poll(&p, 1, READY_TIMEOUT_MS);
  while (rc < 0 && errno == EINTR);
  if (rc == 0) hz_log(HZ_WARN, "handoff.not_ready", "timeout_ms=%d", READY_TIMEOUT_MS);
  close(ready[0]);
}

void hz_deadman_start(int proc_fd, int seconds) {
  if (seconds <= 0) return;
  char path[64];
  snprintf(path, sizeof(path), "%d/root" HZ_BOOT_OK_PATH, getpid());
  pid_t pid = fork();
  if (pid < 0) hz_log(HZ_ERR, "deadman.fork", "errno=%d", errno);
  if (pid) return;
  signal(SIGTERM, SIG_IGN);
  hz_log(HZ_INFO, "deadman.armed", "seconds=%d", seconds);
  sleep_ms(seconds * 1000);
  if (has(proc_fd, path)) {
    hz_log(HZ_INFO, "deadman.disarmed", "seconds=%d", seconds);
    _exit(0);
  }
  hz_log(HZ_ERR, "deadman.reboot", "seconds=%d missing=%s", seconds, HZ_BOOT_OK_PATH);
  reboot(RB_AUTOBOOT);
  _exit(1);
}
