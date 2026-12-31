// Stand-in for both stages of Android init, used by run_boot.sh.
//
// As /init.real it does what first-stage init does to the mount table: move /dev and /proc into
// the new root, make that root "/", delete the ramdisk and exec /system/bin/init. As
// /system/bin/init it prints the files the overlay was supposed to change, exactly as second-stage
// init would find them.
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <unistd.h>

static void check(int rc, const char *what) {
  if (rc) {
    printf("FATAL %s: %s\n", what, strerror(errno));
    fflush(stdout);
    _exit(1);
  }
}

static void print_file(const char *path) {
  char buf[4096];
  int fd = open(path, O_RDONLY);
  printf("== %s\n", path);
  if (fd < 0) return;
  ssize_t n;
  while ((n = read(fd, buf, sizeof(buf))) > 0) fwrite(buf, 1, n, stdout);
  struct stat st;
  fstat(fd, &st);
  printf("-- mode=%o\n", st.st_mode & 07777);
  close(fd);
}

// Like FreeRamdisk() in AOSP: payload files are gone by the time the overlay is applied.
static void remove_tree(int fd, dev_t dev) {
  DIR *dir = fdopendir(fd);
  for (struct dirent *e; dir && (e = readdir(dir));) {
    struct stat st;
    if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
    if (fstatat(dirfd(dir), e->d_name, &st, AT_SYMLINK_NOFOLLOW) || st.st_dev != dev) continue;
    if (S_ISDIR(st.st_mode)) {
      int sub = openat(dirfd(dir), e->d_name, O_RDONLY | O_DIRECTORY);
      if (sub >= 0) remove_tree(sub, dev);
    }
    unlinkat(dirfd(dir), e->d_name, S_ISDIR(st.st_mode) ? AT_REMOVEDIR : 0);
  }
  closedir(dir);
}

static void write_dm(const char *dir, const char *name) {
  char path[256];
  snprintf(path, sizeof(path), "%s/dm/name", dir);
  for (char *p = path + 1; (p = strchr(p, '/')); p++) {
    *p = 0;
    mkdir(path, 0755);
    *p = '/';
  }
  FILE *f = fopen(path, "w");
  check(!f, path);
  fprintf(f, "%s\n", name);
  fclose(f);
}

// Describe the device below the new root the way sysfs does: fake_dm=<name>[,<name below it>]
static void fake_sysfs(char *names) {
  struct stat st;
  char dir[128];
  check(stat("/image", &st), "stat /image");
  snprintf(dir, sizeof(dir), "/image/sys/dev/block/%u:%u", major(st.st_dev), minor(st.st_dev));
  char *below = strchr(names, ',');
  if (below) *below++ = 0;
  write_dm(dir, names);
  if (below) {
    strcat(dir, "/slaves/dm-11");
    write_dm(dir, below);
  }
}

static void first_stage(char **argv) {
  printf("first-stage argv0=%s pid=%d\n", argv[0], getpid());
  // init aborts if it finds a mount it cannot move, so the shim must not leave any.
  check(mount("tmpfs", "/dev", "tmpfs", 0, "mode=0755"), "mount /dev");
  check(mount("proc", "/proc", "proc", 0, NULL), "mount /proc");
  char line[512];
  FILE *f = fopen("/proc/self/mounts", "r");
  while (f && fgets(line, sizeof(line), f))
    if (strstr(line, "hzos")) printf("LEFTOVER %s", line);
  if (f) fclose(f);
  if (getenv("fake_dm")) fake_sysfs(getenv("fake_dm"));
  const char *delay = getenv("first_stage_delay");
  if (delay) sleep(atoi(delay));
  // Give a traced PID 1 a signal to deliver and a child to reap, as e2fsck would.
  pid_t child = fork();
  if (child == 0) _exit(7);
  int status = 0;
  check(waitpid(child, &status, 0) != child, "waitpid");
  printf("child exit=%d\n", WEXITSTATUS(status));

  struct stat old;
  check(stat("/", &old), "stat /");
  int old_root = open("/", O_RDONLY | O_DIRECTORY);
  check(mount("/image", "/system", NULL, MS_BIND | MS_REC, NULL), "mount /system");
  check(mount("/dev", "/system/dev", NULL, MS_MOVE, NULL), "move /dev");
  check(mount("/proc", "/system/proc", NULL, MS_MOVE, NULL), "move /proc");
  check(chdir("/system"), "chdir");
  check(mount("/system", "/", NULL, MS_MOVE, NULL), "move root");
  check(chroot("."), "chroot");
  remove_tree(old_root, old.st_dev);
  fflush(stdout);
  char *args[] = {"/system/bin/init", "selinux_setup", NULL};
  execv(args[0], args);
  check(1, "exec second stage");
}

int main(int argc, char **argv) {
  if (argc < 2 || strcmp(argv[1], "selinux_setup")) first_stage(argv);
  FILE *f = fopen("/expect.txt", "r");
  char path[256];
  while (f && fgets(path, sizeof(path), f)) {
    path[strcspn(path, "\n")] = 0;
    print_file(path);
  }
  const char *linger = getenv("second_stage_linger");
  if (linger) {
    fflush(stdout);
    if (getenv("boot_ok")) close(open("/dev/hzos/boot_ok", O_WRONLY | O_CREAT, 0644));
    sleep(atoi(linger));
  }
  printf("second-stage done\n");
  return 0;
}
